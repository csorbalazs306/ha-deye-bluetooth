"""The tests of the Deye Bluetooth integration.

transport.py binds bleak's BleakClient when it is imported, and it is imported before any test runs.  Home Assistant's
Bluetooth stack routes BleakClient to its scanners only once its catcher is installed, so the catcher goes in first.
"""
from habluetooth.usage import install_multiple_bleak_catcher

install_multiple_bleak_catcher()
