#!/usr/bin/env python3
"""
USDC Approval Script for Polymarket Trading
Approves USDC.e token for the CLOB contract to spend on Polygon
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from dotenv import load_dotenv


def approve_usdc_for_clob():
    """Approve USDC for Polymarket CLOB contract."""
    load_dotenv()
    
    private_key = os.getenv("POLY_PRIVATE_KEY", "").strip()
    funder = os.getenv("POLY_FUNDER", "").strip()
    
    if not private_key or not funder:
        print("❌ ERROR: POLY_PRIVATE_KEY or POLY_FUNDER not set in .env\n")
        return False
    
    print("\n" + "="*70)
    print("  USDC APPROVAL FOR POLYMARKET CLOB")
    print("="*70 + "\n")
    
    print(f"Wallet Address: {funder}")
    print(f"Action: Approve USDC.e for Polymarket CLOB trading\n")
    
    try:
        from web3 import Web3
        from eth_account import Account
        
        # ERC20 ABI for approve function
        ERC20_ABI = [
            {
                "constant": False,
                "inputs": [
                    {"name": "spender", "type": "address"},
                    {"name": "amount", "type": "uint256"}
                ],
                "name": "approve",
                "outputs": [{"name": "", "type": "bool"}],
                "type": "function",
            },
            {
                "constant": True,
                "inputs": [
                    {"name": "owner", "type": "address"},
                    {"name": "spender", "type": "address"}
                ],
                "name": "allowance",
                "outputs": [{"name": "", "type": "uint256"}],
                "type": "function",
            }
        ]
        
        # Polygon setup with multiple RPC endpoints
        POLYGON_RPCS = [
            "https://polygon-rpc.com",
            "https://rpc-mainnet.matic.quiknode.pro",
            "https://polygon-rpc.allthatnode.com:8545",
        ]
        # Match the Polygon USDC.e contract used by the wallet checker.
        USDC_CONTRACT = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
        CLOB_CONTRACT = "0xcb1ACF58535f06461db61e76010F675682f61553"  # Polymarket CLOB
        
        print("[1/4] Connecting to Polygon network...")
        w3 = None
        for rpc in POLYGON_RPCS:
            try:
                test_w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 5}))
                if test_w3.is_connected():
                    w3 = test_w3
                    print(f"✓ Connected to {rpc[:30]}...")
                    break
            except:
                continue
        
        if w3 is None:
            print("❌ Failed to connect to Polygon (all RPC endpoints failed)")
            print("   Try again in a moment")
            return False
        
        print("[2/4] Preparing transaction...")
        
        # Derive account from private key
        pk_clean = private_key[2:] if private_key.startswith("0x") else private_key
        account = Account.from_key(pk_clean)
        
        # Create USDC contract instance
        usdc_contract = w3.eth.contract(
            address=Web3.to_checksum_address(USDC_CONTRACT),
            abi=ERC20_ABI
        )
        
        # Check current allowance
        current_allowance = usdc_contract.functions.allowance(
            Web3.to_checksum_address(funder),
            Web3.to_checksum_address(CLOB_CONTRACT)
        ).call()
        
        print(f"   Current allowance: ${float(current_allowance) / 1e6:.2f}")
        
        # Build approval transaction (approve unlimited amount)
        # 2^256 - 1 = maximum approval
        MAX_AMOUNT = 2**256 - 1
        
        approve_fn = usdc_contract.functions.approve(
            Web3.to_checksum_address(CLOB_CONTRACT),
            MAX_AMOUNT
        )
        
        # Estimate gas
        print("[3/4] Estimating gas...")
        gas_estimate = approve_fn.estimate_gas({"from": account.address})
        print(f"   Estimated gas: {gas_estimate:,}")
        
        # Get current gas price
        gas_price = w3.eth.gas_price
        gas_cost_matic = (gas_estimate * gas_price) / 1e18
        print(f"   Gas cost: ~{gas_cost_matic:.6f} MATIC")
        
        # Build transaction
        tx = approve_fn.build_transaction({
            "from": account.address,
            "gas": int(gas_estimate * 1.2),  # 20% buffer
            "gasPrice": gas_price,
            "nonce": w3.eth.get_transaction_count(account.address),
        })
        
        print("\n[4/4] Signing and sending transaction...")
        print("   Waiting a few seconds...\n")
        
        # Sign and send
        signed_tx = account.sign_transaction(tx)
        raw_tx = getattr(signed_tx, "rawTransaction", None) or getattr(signed_tx, "raw_transaction")
        tx_hash = w3.eth.send_raw_transaction(raw_tx)
        
        print("Transaction sent!")
        print(f"   Tx Hash: {tx_hash.hex()}")
        print(f"   View on Polygonscan: https://polygonscan.com/tx/{tx_hash.hex()}\n")
        
        print("Waiting for confirmation (this may take 1-2 minutes)...\n")
        
        # Wait for confirmation
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=300)
        
        if receipt["status"] == 1:
            print("Approval successful!\n")
            
            # Check new allowance
            new_allowance = usdc_contract.functions.allowance(
                Web3.to_checksum_address(funder),
                Web3.to_checksum_address(CLOB_CONTRACT)
            ).call()
            
            print("New allowance: Unlimited")
            print(f"   (Value: ${float(new_allowance) / 1e6:.2f} if limited)\n")
            
            print("="*70)
            print("  USDC APPROVED FOR TRADING")
            print("="*70)
            print("\nNext steps:")
            print("1. Run: python scripts/check_wallet.py")
            print("2. You should now see your USDC.e balance")
            print("3. Start trading: .\\scripts\\run_live.ps1\n")
            
            return True
        else:
            print("Transaction failed!")
            print(f"   Status: {receipt['status']}")
            return False
        
    except Exception as e:
        print(f"\nError: {str(e)}\n")
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    success = approve_usdc_for_clob()
    sys.exit(0 if success else 1)
