#!/usr/bin/env python3
"""Quick link helper for checking wallet on Polygonscan"""
import sys

if len(sys.argv) > 1:
    address = sys.argv[1]
else:
    address = "0xc9fdbf87cb7dfb65f58d71f957f8c0c35238d3a0"

link = f"https://polygonscan.com/address/{address}"
print(f"\n📊 Polygonscan Link for {address}:\n{link}\n")
print("Things to check:")
print("  1. Do you see USDC token transfers?")
print("  2. Are they marked as 'Confirmed'?")
print("  3. Is the value 5 USDC?")
print()
