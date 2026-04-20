#!/usr/bin/env python3
"""
Wallet Connection & Balance Checker
Shows wallet connection status, trading balance, and open positions on Polymarket
"""
import os
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from dotenv import load_dotenv
import requests


def _to_usdc(raw):
    value = float(raw or 0)
    return value / 1_000_000 if abs(value) > 1_000 else value


def _parse_signature_type(raw):
    value = (raw or "0").split("#", 1)[0].strip()
    return int(value or "0")


def _signature_type_label(signature_type: int) -> str:
    return {
        0: "direct EOA/private key",
        1: "Magic/email wallet",
        2: "browser wallet proxy",
    }.get(signature_type, "unknown")


def _format_allowance_usdc(value: float) -> str:
    # Unlimited approvals appear as max uint256 on-chain; don't print the raw integer.
    if value >= 1_000_000_000:
        return "Unlimited"
    return f"${value:,.2f}"


def check_wallet():
    """Check wallet connection and display balance."""
    load_dotenv()
    
    # Get credentials from .env
    private_key = os.getenv("POLY_PRIVATE_KEY", "").strip()
    funder = os.getenv("POLY_FUNDER", "").strip()
    signature_type = _parse_signature_type(os.getenv("POLY_SIGNATURE_TYPE", "0"))
    
    print("\n" + "="*70)
    print("  POLYMARKET WALLET CONNECTION CHECK")
    print("="*70 + "\n")
    
    # Validate private key exists
    if not private_key:
        print("[ERROR] POLY_PRIVATE_KEY not set in .env\n")
        return False
    
    if not funder:
        print("[ERROR] POLY_FUNDER not set in .env\n")
        return False
    
    # Derive address from private key
    try:
        from eth_account import Account
        
        pk_clean = private_key[2:] if private_key.startswith("0x") else private_key
        if len(pk_clean) != 64:
            print(f"[ERROR] Invalid private key length: {len(pk_clean)} (expected 64)\n")
            return False
        
        account = Account.from_key(pk_clean)
        derived_addr = account.address
        
    except Exception as e:
        print(f"[ERROR] Failed to derive address from private key: {e}\n")
        return False
    
    print(f"[OK] Private Key: {private_key[:10]}...{private_key[-8:]}")
    print(f"[OK] Derived Address: {derived_addr}")
    print(f"[OK] Funder Address: {funder}\n")
    print(f"[OK] Signature Type: {signature_type} ({_signature_type_label(signature_type)})")
    
    if derived_addr.lower() == funder.lower():
        print("[OK] Signer matches funder (direct EOA/private key setup)\n")
    else:
        print("[OK] Signer and funder differ (proxy wallet setup)\n")
    
    # Try to get Polymarket trading balance and positions
    balance_ok = False
    try:
        print("Checking Polymarket trading balance...")
        balance_ok = get_polymarket_balance(funder, private_key, signature_type)
        
        print("\n" + "-"*70)
        print("Checking open positions...")
        get_open_positions(funder)
        
        print("\n" + "-"*70)
        check_transaction_status(funder)
        
    except Exception as e:
        print(f"\n[WARN] Balance check failed: {str(e)[:100]}...\n")
    
    print("="*70)
    if balance_ok:
        print("  CONNECTION STATUS: [OK] AUTHENTICATED WALLET ACCESS OK")
        print("  NOTE: Order posting can still fail if signer/funder/signature_type do not match exchange expectations")
    else:
        print("  CONNECTION STATUS: [WARN] AUTHENTICATED WALLET ACCESS FAILED")
    print("="*70 + "\n")
    
    return balance_ok


def get_polymarket_balance(funder_address, private_key, signature_type):
    """Get USDC.e collateral balance from Polymarket CLOB."""
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType, OpenOrderParams
        
        HOST = "https://clob.polymarket.com"
        CHAIN_ID = 137
        
        print("   [1/3] Creating Polymarket client...")
        
        # Create temp client to derive API credentials
        temp_client = ClobClient(
            host=HOST,
            chain_id=CHAIN_ID,
            key=private_key,
            funder=funder_address,
            signature_type=signature_type,
        )
        print("   [2/3] Deriving API credentials...")
        creds = temp_client.create_or_derive_api_creds()
        
        # Create authenticated client using the same signature_type as the live bot.
        print("   [3/3] Connecting to CLOB...")
        client = ClobClient(
            host=HOST,
            chain_id=CHAIN_ID,
            key=private_key,
            creds=creds,
            funder=funder_address,
            signature_type=signature_type,
        )
        
        # Get USDC.e collateral balance
        print("   [4/5] Querying balance...")
        balance_data = client.get_balance_allowance(
            params=BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
        )
        
        # CLOB may return a single allowance or an allowances map keyed by spender.
        balance = _to_usdc(balance_data.get("balance", 0))
        allowances = balance_data.get("allowances")
        if isinstance(allowances, dict) and allowances:
            allowance = max(_to_usdc(v) for v in allowances.values())
        else:
            allowance = _to_usdc(balance_data.get("allowance", 0))
        
        print(f"\n[OK] Balance query successful")
        print(f"Balance: ${balance:,.2f}")
        print(f"   Allowance: {_format_allowance_usdc(allowance)}")
        print(f"   API key: {creds.api_key[:6]}...")

        print("   [5/5] Querying authenticated open orders...")
        open_orders = client.get_orders(OpenOrderParams())
        print(f"[OK] Private order endpoint reachable ({len(open_orders)} open orders)")
        
        if balance == 0:
            print("\n[WARN] Balance is $0.00")
            print("   Possible reasons:")
            print("   - Transaction is still pending (check Polygonscan)")
            print("   - USDC may not have arrived yet (wait 1-2 mins)")
            print("   - Check funder address is correct")
            print(f"   - Address: {funder_address}")
        return True
        
    except ImportError:
        print("[WARN] py-clob-client not available")
        return False
    except Exception as e:
        import traceback
        print(f"[WARN] Balance check error:")
        print(f"   {str(e)[:120]}")
        print(f"\n   Full error: {traceback.format_exc()[:200]}")
        return False


def get_open_positions(user_address):
    """Get open positions from Polymarket Data API."""
    try:
        DATA_API = "https://data-api.polymarket.com"
        
        # Get open positions
        resp = requests.get(
            f"{DATA_API}/positions",
            params={"user": user_address},
            timeout=10
        )
        resp.raise_for_status()
        positions = resp.json()
        
        if not positions:
            print("\nOpen Positions: None")
            return
        
        print(f"\nOpen Positions: {len(positions)}")
        total_position_value = 0
        for pos in positions[:5]:  # Show first 5
            title = pos.get("title", "Unknown")[:50]
            outcome = pos.get("outcome", "YES")
            size = float(pos.get("size", 0))
            cur_price = float(pos.get("curPrice", 0))
            current_value = float(pos.get("currentValue", 0))
            print(f"   - {outcome}: {size:.4f} @ ${cur_price:.4f} - {title}...")
            total_position_value += current_value
        
        if len(positions) > 5:
            print(f"   ... and {len(positions) - 5} more")
        # Query portfolio value (all positions + collateral combined)
        resp = requests.get(
            f"{DATA_API}/value",
            params={"user": user_address},
            timeout=10
        )
        resp.raise_for_status()
        value_data = resp.json()
        if isinstance(value_data, list):
            value_data = value_data[0] if value_data else {}
        if not isinstance(value_data, dict):
            value_data = {}
        total_portfolio_value = float(value_data.get("value", 0))
        total_position_value = float(value_data.get("totalPositionValue", total_position_value))
        
        print(f"\nPortfolio Value: ${total_portfolio_value:,.2f}")
        if total_position_value > 0:
            print(f"   Position Value: ${total_position_value:,.2f}")
        
    except Exception as e:
        print(f"[WARN] Could not fetch positions: {str(e)[:80]}")


def check_transaction_status(address):
    """Check recent USDC transfers for this address."""
    try:
        # Use PolygonScan API to check recent USDC.e transfers
        POLYGONSCAN_API = "https://api.polygonscan.com/api"
        USDC_CONTRACT = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"  # USDC.e on Polygon
        
        print("   Checking recent USDC transfers on Polygonscan...")
        
        resp = requests.get(
            POLYGONSCAN_API,
            params={
                "module": "account",
                "action": "tokentx",
                "contractaddress": USDC_CONTRACT,
                "address": address,
                "startblock": 0,
                "endblock": 99999999,
                "sort": "desc",
                "apikey": "YourApiKeyToken"  # Free tier works without key
            },
            timeout=10
        )
        resp.raise_for_status()
        data = resp.json()
        
        if data.get("status") != "1" or not data.get("result"):
            print("   No recent USDC transfers found")
            return
        
        txs = data.get("result", [])[:3]
        print(f"\n   Recent USDC transfers ({len(txs)}):")
        
        for tx in txs:
            value = float(tx.get("value", 0)) / 1e6
            to_addr = tx.get("to", "").lower()
            from_addr = tx.get("from", "").lower()
            tx_hash = tx.get("hash", "")
            status = "+" if to_addr == address.lower() else "->"
            
            if to_addr == address.lower():
                print(f"   {status} +${value:.2f} (received)")
            else:
                print(f"   {status} -${value:.2f} (sent)")
            
            print(f"      Tx: {tx_hash[:10]}...")
        
    except Exception as e:
        pass  # Silent fail - don't spam errors


if __name__ == "__main__":
    success = check_wallet()
    sys.exit(0 if success else 1)
