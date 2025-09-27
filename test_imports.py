import sys
import pkg_resources

def check_package(package_name):
    try:
        dist = pkg_resources.get_distribution(package_name)
        print(f"{package_name} {dist.version} is installed at {dist.location}")
        return True
    except pkg_resources.DistributionNotFound:
        print(f"{package_name} is NOT installed")
        return False

# Check backtrader
check_package('backtrader')

# Try to import backtrader
try:
    import backtrader as bt
    print("Successfully imported backtrader!")
except Exception as e:
    print(f"Error importing backtrader: {e}")

# Print Python path
print("\nPython Path:")
for path in sys.path:
    print(f"  {path}")
