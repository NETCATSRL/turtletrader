import os
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import time
import logging
from dotenv import load_dotenv
from telegram import Bot
from telegram.error import TelegramError

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('turtle_trader.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()

class TurtleTrader:
    def __init__(self, symbol='BTC/USDT', timeframe='1h', atr_period=20, donchian_channel=20, risk_per_trade=0.01):
        """
        Initialize the Turtle Trading strategy.
        
        Args:
            symbol (str): Trading pair symbol (e.g., 'BTC/USDT')
            timeframe (str): Timeframe for the strategy (e.g., '1h', '4h', '1d')
            atr_period (int): Period for Average True Range calculation
            donchian_channel (int): Period for Donchian Channel calculation
            risk_per_trade (float): Risk per trade as a percentage of capital
        """
        self.symbol = symbol
        self.timeframe = timeframe
        self.atr_period = atr_period
        self.donchian_channel = donchian_channel
        self.risk_per_trade = risk_per_trade
        
        # Initialize Telegram bot
        self.telegram_bot = None
        self.telegram_chat_id = None
        self._init_telegram()
        
        # Initialize exchange (using Binance as an example)
        self.exchange = ccxt.binance({
            'enableRateLimit': True,
            'options': {
                'defaultType': 'future',  # or 'spot' for spot trading
            },
            # Uncomment and add your API credentials if needed
            # 'apiKey': os.getenv('EXCHANGE_API_KEY'),
            # 'secret': os.getenv('EXCHANGE_SECRET'),
        })
        
        # Trading state
        self.position = None
        self.entry_price = None
        self.stop_loss = None
        self.take_profit = None
        self.entry_time = None
        
        logger.info(f"TurtleTrader initialized for {self.symbol} on {self.timeframe} timeframe")
    
    def _init_telegram(self):
        """Initialize Telegram bot if credentials are provided."""
        token = os.getenv('TELEGRAM_BOT_TOKEN')
        chat_id = os.getenv('TELEGRAM_CHAT_ID')
        
        if token and chat_id:
            try:
                self.telegram_bot = Bot(token=token)
                self.telegram_chat_id = chat_id
                logger.info("Telegram bot initialized successfully")
                self.send_telegram_message("🚀 TurtleTrader is now running!")
            except Exception as e:
                logger.error(f"Failed to initialize Telegram bot: {e}")
        else:
            logger.warning("Telegram credentials not found. Notifications will be disabled.")
    
    def send_telegram_message(self, message):
        """Send a message via Telegram."""
        if self.telegram_bot and self.telegram_chat_id:
            try:
                self.telegram_bot.send_message(chat_id=self.telegram_chat_id, text=message)
                return True
            except TelegramError as e:
                logger.error(f"Failed to send Telegram message: {e}")
        return False
    
    def fetch_historical_data(self, limit=100):
        """Fetch historical OHLCV data."""
        try:
            ohlcv = self.exchange.fetch_ohlcv(self.symbol, self.timeframe, limit=limit)
            df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            df.set_index('timestamp', inplace=True)
            return df.astype(float)
        except Exception as e:
            logger.error(f"Error fetching historical data: {e}")
            return None
    
    def calculate_indicators(self, df):
        """Calculate technical indicators for the strategy."""
        try:
            # Calculate Donchian Channel
            df['high_channel'] = df['high'].rolling(window=self.donchian_channel).max()
            df['low_channel'] = df['low'].rolling(window=self.donchian_channel).min()
            
            # Calculate ATR (Average True Range)
            high_low = df['high'] - df['low']
            high_close = (df['high'] - df['close'].shift()).abs()
            low_close = (df['low'] - df['close'].shift()).abs()
            
            df['true_range'] = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
            df['atr'] = df['true_range'].rolling(window=self.atr_period).mean()
            
            return df
        except Exception as e:
            logger.error(f"Error calculating indicators: {e}")
            return None
    
    def check_entry_signal(self, df):
        """Check for entry signals based on Turtle Trading rules."""
        if len(df) < self.donchian_channel + 1:
            return None
        
        current = df.iloc[-1]
        previous = df.iloc[-2]
        
        # Long entry: Price breaks above the Donchian high
        if current['close'] > current['high_channel'] and previous['close'] <= previous['high_channel']:
            return 'long'
        
        # Short entry: Price breaks below the Donchian low
        if current['close'] < current['low_channel'] and previous['close'] >= previous['low_channel']:
            return 'short'
        
        return None
    
    def check_exit_signal(self, df, position):
        """Check for exit signals based on position and price action."""
        if position is None:
            return None
        
        current = df.iloc[-1]
        
        # Exit long position if price drops below the Donchian low
        if position == 'long' and current['close'] < current['low_channel']:
            return 'exit_long'
        
        # Exit short position if price rises above the Donchian high
        if position == 'short' and current['close'] > current['high_channel']:
            return 'exit_short'
        
        return None
    
    def calculate_position_size(self, entry_price, stop_loss, balance=1000):
        """Calculate position size based on risk per trade and stop loss."""
        risk_amount = balance * self.risk_per_trade
        risk_per_unit = abs(entry_price - stop_loss)
        
        if risk_per_unit == 0:
            return 0
            
        position_size = risk_amount / risk_per_unit
        return position_size
    
    def run_strategy(self):
        """Run the Turtle Trading strategy in a loop."""
        logger.info(f"Starting Turtle Trading strategy for {self.symbol} on {self.timeframe} timeframe")
        
        while True:
            try:
                # Fetch historical data
                df = self.fetch_historical_data(limit=100)
                if df is None or df.empty:
                    logger.warning("No data received. Retrying...")
                    time.sleep(60)
                    continue
                
                # Calculate indicators
                df = self.calculate_indicators(df)
                if df is None:
                    logger.warning("Failed to calculate indicators. Retrying...")
                    time.sleep(60)
                    continue
                
                # Check for exit signals first
                if self.position:
                    exit_signal = self.check_exit_signal(df, self.position)
                    if exit_signal:
                        self.close_position(df.iloc[-1]['close'], exit_signal)
                
                # Check for entry signals if not in a position
                if not self.position:
                    entry_signal = self.check_entry_signal(df)
                    if entry_signal:
                        self.open_position(df, entry_signal)
                
                # Sleep until the next candle
                self.wait_for_next_candle()
                
            except KeyboardInterrupt:
                logger.info("Strategy stopped by user")
                if self.telegram_bot:
                    self.send_telegram_message("🛑 TurtleTrader has been stopped manually")
                break
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                time.sleep(60)  # Wait a minute before retrying
    
    def open_position(self, df, signal):
        """Open a new position based on the signal."""
        current = df.iloc[-1]
        self.position = signal
        self.entry_price = current['close']
        self.entry_time = datetime.now()
        
        # Set stop loss and take profit based on ATR
        atr = current['atr']
        
        if signal == 'long':
            self.stop_loss = current['low_channel']
            self.take_profit = self.entry_price + (2 * atr)
            message = (
                f"📈 ENTRY SIGNAL: {self.symbol} LONG\n"
                f"Entry Price: {self.entry_price:.2f}\n"
                f"Stop Loss: {self.stop_loss:.2f}\n"
                f"Take Profit: {self.take_profit:.2f}\n"
                f"Time: {self.entry_time.strftime('%Y-%m-%d %H:%M:%S')}"
            )
        else:  # short
            self.stop_loss = current['high_channel']
            self.take_profit = self.entry_price - (2 * atr)
            message = (
                f"📉 ENTRY SIGNAL: {self.symbol} SHORT\n"
                f"Entry Price: {self.entry_price:.2f}\n"
                f"Stop Loss: {self.stop_loss:.2f}\n"
                f"Take Profit: {self.take_profit:.2f}\n"
                f"Time: {self.entry_time.strftime('%Y-%m-%d %H:%M:%S')}"
            )
        
        # Calculate position size (example with fixed balance)
        balance = 1000  # Replace with actual account balance
        position_size = self.calculate_position_size(
            self.entry_price, 
            self.stop_loss, 
            balance
        )
        
        message += f"\nPosition Size: {position_size:.6f} {self.symbol.split('/')[0]}"
        
        logger.info(f"Entry signal: {message}")
        self.send_telegram_message(message)
        
        # Here you would place the actual order with the exchange
        # self.place_order(signal, position_size, self.entry_price, self.stop_loss, self.take_profit)
    
    def close_position(self, exit_price, exit_signal):
        """Close the current position."""
        if not self.position:
            return
        
        exit_time = datetime.now()
        holding_period = (exit_time - self.entry_time) if self.entry_time else timedelta()
        
        # Calculate P&L
        if self.position == 'long':
            pnl_pct = ((exit_price - self.entry_price) / self.entry_price) * 100
        else:  # short
            pnl_pct = ((self.entry_price - exit_price) / self.entry_price) * 100
        
        message = (
            f"🏁 EXIT SIGNAL: {self.symbol} {self.position.upper()} CLOSED\n"
            f"Exit Price: {exit_price:.2f}\n"
            f"Entry Price: {self.entry_price:.2f}\n"
            f"P&L: {pnl_pct:.2f}%\n"
            f"Holding Period: {str(holding_period)}\n"
            f"Time: {exit_time.strftime('%Y-%m-%d %H:%M:%S')}"
        )
        
        logger.info(f"Exit signal: {message}")
        self.send_telegram_message(message)
        
        # Reset position
        self.position = None
        self.entry_price = None
        self.stop_loss = None
        self.take_profit = None
        self.entry_time = None
        
        # Here you would close the actual order with the exchange
        # self.close_order()
    
    def wait_for_next_candle(self):
        """Wait until the next candle starts."""
        # Get the current time and calculate sleep time
        now = datetime.utcnow()
        
        # Calculate time until next candle (simplified)
        if 'h' in self.timeframe:
            minutes = int(self.timeframe.replace('h', '')) * 60
        elif 'm' in self.timeframe:
            minutes = int(self.timeframe.replace('m', ''))
        else:
            minutes = 60  # Default to 1 hour
        
        next_candle = now + timedelta(minutes=minutes)
        next_candle = next_candle.replace(second=0, microsecond=0)
        sleep_seconds = (next_candle - now).total_seconds()
        
        if sleep_seconds > 0:
            logger.debug(f"Sleeping for {sleep_seconds:.0f} seconds until next candle")
            time.sleep(sleep_seconds)
        else:
            # In case we're already into the next candle
            time.sleep(1)

def main():
    # Initialize and run the TurtleTrader
    trader = TurtleTrader(
        symbol='BTC/USDT',
        timeframe='1h',  # 1-hour timeframe
        atr_period=20,
        donchian_channel=20,
        risk_per_trade=0.01  # 1% risk per trade
    )
    
    try:
        trader.run_strategy()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        if trader.telegram_bot:
            trader.send_telegram_message(f"❌ FATAL ERROR: {str(e)}")

if __name__ == "__main__":
    main()
