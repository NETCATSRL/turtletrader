import backtrader as bt
import pandas as pd
import yfinance as yf
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
import os
import time
import ccxt
import argparse

class TurtleStrategy(bt.Strategy):
    params = (
        ('donchian_period', 20),
        ('atr_period', 20),
        ('risk_per_trade', 0.01),
        ('printlog', True)
    )

    def log(self, txt, dt=None, doprint=False):
        """Logging function for this strategy"""
        if self.params.printlog or doprint:
            dt = dt or self.datas[0].datetime.date(0)
            print(f'{dt.isoformat()}, {txt}')

    def __init__(self):
        # Keep references to the data series
        self.data_close = self.datas[0].close
        self.data_high = self.datas[0].high
        self.data_low = self.datas[0].low
        
        # Calculate indicators
        # Donchian channels excluding the current bar: use shifted highs/lows
        self.donchian_high = bt.indicators.Highest(self.data_high(-1), period=self.p.donchian_period)
        self.donchian_low = bt.indicators.Lowest(self.data_low(-1), period=self.p.donchian_period)
        self.atr = bt.indicators.ATR(self.datas[0], period=self.p.atr_period)
        
        # Track orders and position
        self.order = None
        self.buy_price = None
        self.buy_cost = None
        self.stop_price = None
        self.take_profit = None
        self.position_size = 0
        
        # Performance tracking
        self.trade_count = 0
        self.win_count = 0
        self.total_return = 0.0
        self.max_drawdown = 0.0
        self.peak = 0.0
        
    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
            
        if order.status in [order.Rejected]:
            self.log('Order Rejected')
            self.order = None
            return
            
        if order.status in [order.Canceled, order.Margin, order.Expired]:
            self.log('Order Canceled/Margin/Expired')
            self.order = None
            return
            
        if order.status in [order.Completed]:
            if order.isbuy():
                self.buy_price = order.executed.price
                # Track total cost (including commission)
                try:
                    self.buy_cost = float(order.executed.value) + float(order.executed.comm)
                except Exception:
                    self.buy_cost = float(order.executed.value)
                self.stop_price = order.executed.price - (2 * self.atr[0])
                self.take_profit = order.executed.price + (4 * self.atr[0])
                self.log(
                    f'BUY EXECUTED - Price: {order.executed.price:.2f}, '
                    f'Cost: {order.executed.value:.2f}, Comm: {order.executed.comm:.2f}'
                )
            elif order.issell():
                self.log(
                    f'SELL EXECUTED - Price: {order.executed.price:.2f}, '
                    f'Cost: {order.executed.value:.2f}, Comm: {order.executed.comm:.2f}'
                )
                self.bar_executed = len(self)
        
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            self.log('Order Canceled/Margin/Rejected')
        
        self.order = None
    
    def notify_trade(self, trade):
        if trade.isclosed:
            self.trade_count += 1
            # Compute PnL% vs recorded buy_cost to avoid attribute issues
            denom = self.buy_cost if self.buy_cost and self.buy_cost != 0 else None
            pnl_pct = (trade.pnlcomm / denom) * 100 if denom else 0.0
            self.total_return += pnl_pct
            if pnl_pct > 0:
                self.win_count += 1
            self.log(f'TRADE CLOSED - PnL: {trade.pnlcomm:.2f} ({pnl_pct:.2f}%)')
            # Reset entry trackers after a full exit
            self.buy_price = None
            self.buy_cost = None
    
    def next(self):
        # Skip if we don't have enough data yet
        if len(self) < self.p.donchian_period + 1:
            return
            
        # Check if we are in the market
        if self.order:
            # Wait for pending order to complete
            return

        if not self.position:
            # Classical Turtle: breakout above prior N-bar high
            if self.data_close[0] > self.donchian_high[0] and self.data_close[-1] <= self.donchian_high[-1]:
                # Position sizing: risk = 2*ATR; units determined by risk/cost per unit
                risk_amount = self.broker.get_cash() * self.p.risk_per_trade
                risk_per_unit = max(self.atr[0] * 2.0, 1e-9)
                # Risk-based units
                size_risk = risk_amount / risk_per_unit
                # Cash affordability cap
                price = float(self.data_close[0])
                size_cash = max(self.broker.get_cash() / price, 0)
                # Final size is the min of both, with a safety cap (e.g., 50% of cash to avoid over-allocation)
                size = max(min(size_risk, size_cash * 0.5), 0)
                if size > 0:
                    self.order = self.buy(size=size)
                    self.log(f'BUY CREATE - Size: {size:.6f}, Price: {self.data_close[0]:.2f}')
            
        else:  # We have a position
            # Check for exit conditions
            if self.data_close[0] < self.donchian_low[0]:
                # Close current position size to avoid over-selling
                self.order = self.sell(size=self.position.size)
                self.log(f'SELL CREATE - Size: {self.position.size:.6f}, Price: {self.data_close[0]:.2f}')
    
    def stop(self):
        # Calculate performance metrics
        if self.trade_count > 0:
            win_rate = (self.win_count / self.trade_count) * 100
            avg_return = self.total_return / self.trade_count
        else:
            win_rate = 0
            avg_return = 0
            
        self.log(f'\n===== BACKTEST RESULTS =====')
        self.log(f'Final Portfolio Value: {self.broker.get_value():.2f}')
        self.log(f'Total Trades: {self.trade_count}')
        self.log(f'Win Rate: {win_rate:.2f}%')
        self.log(f'Average Return per Trade: {avg_return:.2f}%')
        self.log('===========================')

def fetch_data(symbol='BTC/USDT', start_date='2023-01-01', end_date=None, timeframe='1h', source='ccxt'):
    """Fetch historical data from the chosen source.
    - source='ccxt': Binance spot OHLCV for crypto symbols like BTC/USDT
    - source='yfinance': Yahoo Finance symbols like BTC-USD
    """
    if end_date is None:
        end_date = datetime.now().strftime('%Y-%m-%d')

    if source == 'yfinance':
        print(f"Downloading {symbol} data from {start_date} to {end_date} via yfinance...")
        try:
            data = yf.download(symbol, start=start_date, end=end_date, interval=timeframe, progress=False, threads=True)
        except Exception as e:
            print(f"yfinance error: {e}")
            data = pd.DataFrame()
        if data is not None and not data.empty:
            data.rename(columns={
                'Open': 'open',
                'High': 'high',
                'Low': 'low',
                'Close': 'close',
                'Volume': 'volume',
                'Adj Close': 'adj_close'
            }, inplace=True)
    else:
        print(f"Downloading {symbol} data from {start_date} to {end_date} via CCXT (Binance)...")
        exchange = ccxt.binance({'enableRateLimit': True})
        market_symbol = symbol
        ccxt_tf = timeframe

        # Calculate since timestamp in ms
        since_dt = datetime.fromisoformat(start_date)
        since_ms = int(since_dt.timestamp() * 1000)

        all_ohlcv = []
        limit = 1000  # binance max for 1h
        while True:
            try:
                ohlcv = exchange.fetch_ohlcv(market_symbol, timeframe=ccxt_tf, since=since_ms, limit=limit)
            except Exception as e:
                print(f"CCXT fetch error: {e}. Retrying in 5s...")
                time.sleep(5)
                continue

            if not ohlcv:
                break

            all_ohlcv.extend(ohlcv)
            # Advance since to last timestamp + 1ms
            last_ts = ohlcv[-1][0]
            new_since = last_ts + 1
            if new_since == since_ms:
                # No progress
                break
            since_ms = new_since

            # Stop if we passed end_date
            if end_date:
                end_dt = datetime.fromisoformat(end_date)
                if last_ts >= int(end_dt.timestamp() * 1000):
                    break

            # Be nice to API
            time.sleep(exchange.rateLimit / 1000)

        if not all_ohlcv:
            raise RuntimeError("Failed to fetch data from CCXT")

        df = pd.DataFrame(all_ohlcv, columns=['datetime', 'open', 'high', 'low', 'close', 'volume'])
        df['datetime'] = pd.to_datetime(df['datetime'], unit='ms')
        df.set_index('datetime', inplace=True)
        data = df

    # Ensure we have enough rows for indicators
    if data is None or data.empty or len(data) < 60:
        raise RuntimeError("Not enough data rows to run the backtest (need > 60 bars)")

    # Create a backtrader data feed
    data_feed = bt.feeds.PandasData(
        dataname=data,
        datetime=None,  # Use index as datetime
        open='open',
        high='high',
        low='low',
        close='close',
        volume='volume',
        openinterest=None
    )

    return data_feed

def run_backtest():
    parser = argparse.ArgumentParser(description='Backtest Turtle Strategy')
    parser.add_argument('--source', choices=['ccxt', 'yfinance'], default='ccxt')
    parser.add_argument('--symbol', type=str, default='BTC/USDT', help='Symbol (CCXT: BTC/USDT, yfinance: BTC-USD)')
    parser.add_argument('--start', type=str, default='2023-01-01', help='Start date YYYY-MM-DD')
    parser.add_argument('--timeframe', type=str, default='1h', help='Timeframe (e.g., 1h, 4h, 1d)')
    parser.add_argument('--donchian', type=int, default=20)
    parser.add_argument('--atr', type=int, default=20)
    parser.add_argument('--risk', type=float, default=0.01)
    args = parser.parse_args()
    # Create a cerebro entity
    cerebro = bt.Cerebro()
    
    # Add a strategy
    cerebro.addstrategy(
        TurtleStrategy,
        donchian_period=args.donchian,
        atr_period=args.atr,
        risk_per_trade=args.risk
    )
    
    # Add the data feed
    data = fetch_data(
        symbol=args.symbol,
        start_date=args.start,
        timeframe=args.timeframe,
        source=args.source
    )
    cerebro.adddata(data)
    
    # Set our desired cash start
    cash = 10000.0
    cerebro.broker.setcash(cash)
    
    # Set the commission - 0.1% of the trade value
    cerebro.broker.setcommission(commission=0.001)
    
    # Add analyzers
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name='sharpe')
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name='drawdown')
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name='trades')
    
    print('Starting Portfolio Value: %.2f' % cerebro.broker.getvalue())
    
    # Run the backtest
    results = cerebro.run()
    
    # Print the final portfolio value
    print('Final Portfolio Value: %.2f' % cerebro.broker.getvalue())
    
    # Print the analysis
    strat = results[0]
    
    # Safely extract analyzers (backtrader returns AutoOrderedDicts)
    try:
        sharpe_ratio = strat.analyzers.sharpe.get_analysis() or {}
    except Exception:
        sharpe_ratio = {}
    try:
        drawdown = strat.analyzers.drawdown.get_analysis() or {}
    except Exception:
        drawdown = {}
    try:
        trade_analysis = strat.analyzers.trades.get_analysis() or {}
    except Exception:
        trade_analysis = {}

    # Helper to read nested metrics with defaults
    def nested(d, *keys, default=None):
        cur = d
        for k in keys:
            try:
                cur = cur[k]
            except Exception:
                return default
        return cur

    sr = nested(sharpe_ratio, 'sharperatio', default=None)
    dd_max = nested(drawdown, 'max', 'drawdown', default=None)
    dd_len = nested(drawdown, 'max', 'len', default=None)

    total_closed = nested(trade_analysis, 'total', 'closed', default=0) or 0
    won_total = nested(trade_analysis, 'won', 'total', default=0) or 0
    lost_total = nested(trade_analysis, 'lost', 'total', default=0) or 0

    win_rate = (won_total / total_closed * 100) if total_closed else None

    print('\n===== PERFORMANCE ANALYSIS =====')
    print(f"Sharpe Ratio: {sr:.2f}" if isinstance(sr, (int, float)) else "Sharpe Ratio: N/A")
    print(f"Max Drawdown: {dd_max:.2f}%" if isinstance(dd_max, (int, float)) else "Max Drawdown: N/A")
    print(f"Max Drawdown Period: {dd_len} bars" if isinstance(dd_len, int) else "Max Drawdown Period: N/A")
    print(f"Total Trades: {total_closed}")
    print(f"Winning Trades: {won_total}")
    print(f"Losing Trades: {lost_total}")
    print(f"Win Rate: {win_rate:.2f}%" if isinstance(win_rate, (int, float)) else "Win Rate: N/A")
    print('=============================')
    
    # Plot the result only if we have enough bars
    try:
        plt.rcParams['figure.figsize'] = [12, 8]
        plt.rcParams['figure.dpi'] = 100
        print("\nGenerating performance chart...")
        cerebro.plot(style='candlestick', barup='green', bardown='red')
    except Exception as e:
        print(f"Skipping plot due to error: {e}")
    
    # Save the plot
    if not os.path.exists('backtest_results'):
        os.makedirs('backtest_results')
    
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    plt.savefig(f'backtest_results/turtle_strategy_{timestamp}.png')
    print(f"Backtest results saved to backtest_results/turtle_strategy_{timestamp}.png")

if __name__ == '__main__':
    run_backtest()
