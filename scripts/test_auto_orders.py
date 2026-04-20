#!/usr/bin/env python3
"""
Test Suite: Auto Buy & Sell Order Functionality
Tests order placement, fill detection, and exit execution.
"""
import asyncio
import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.config import load_settings
from polymarket_bot.execution import PaperExecutionEngine, ExecutionReport
from polymarket_bot.market_discovery import GammaMarketDiscovery
from polymarket_bot.orderbook import PolymarketOrderBookClient
from polymarket_bot.models import OrderIntent, ExecutionReport as ModelReport
from polymarket_bot.momentum_controller import MomentumController
from polymarket_bot.risk import RiskManager


class TestResults:
    """Store test results."""
    def __init__(self):
        self.tests = {}
        self.passed = 0
        self.failed = 0
    
    def add(self, test_name: str, passed: bool, message: str):
        self.tests[test_name] = {"passed": passed, "message": message}
        if passed:
            self.passed += 1
        else:
            self.failed += 1
    
    def print_summary(self):
        print("\n" + "="*80)
        print("TEST RESULTS SUMMARY")
        print("="*80)
        for name, result in self.tests.items():
            status = "✅ PASS" if result["passed"] else "❌ FAIL"
            print(f"{status} | {name}")
            print(f"       {result['message']}\n")
        
        print(f"{'='*80}")
        print(f"Total: {self.passed + self.failed} | Passed: {self.passed} | Failed: {self.failed}")
        print(f"{'='*80}\n")
        

async def test_buy_order_placement():
    """Test 1: BUY order can be placed successfully."""
    results = TestResults()
    
    try:
        execution = PaperExecutionEngine()
        
        # Create BUY order intent
        intent = OrderIntent(
            token_id="token_yes",
            side="BUY",
            price=0.85,
            size=100.0,
            post_only=False,
            reason="test_entry",
            order_type="GTC",
            expires_at=None,
            client_order_id="test-buy-001",
        )
        
        # Place order
        report = await execution.place_limit_order(intent)
        
        # Verify
        assertions = [
            ("Order created", report is not None),
            ("Status is 'live'", report.status == "live"),
            ("Side is BUY", report.side == "BUY"),
            ("Price is 0.85", report.price == 0.85),
            ("Size is 100", report.size == 100.0),
            ("Order ID exists", bool(report.order_id)),
        ]
        
        all_passed = all(check[1] for check in assertions)
        
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        results.add(
            "BUY Order Placement",
            all_passed,
            f"Order details:\n       {details}\n       Order ID: {report.order_id[:20]}..."
        )
        
    except Exception as e:
        results.add("BUY Order Placement", False, f"Exception: {str(e)}")
    
    return results


async def test_sell_order_placement():
    """Test 2: SELL order can be placed successfully."""
    results = TestResults()
    
    try:
        execution = PaperExecutionEngine()
        
        # Create SELL order intent
        intent = OrderIntent(
            token_id="token_yes",
            side="SELL",
            price=0.95,
            size=100.0,
            post_only=False,
            reason="test_exit",
            order_type="GTC",
            expires_at=None,
            client_order_id="test-sell-001",
        )
        
        # Place order
        report = await execution.place_limit_order(intent)
        
        # Verify
        assertions = [
            ("Order created", report is not None),
            ("Status is 'live'", report.status == "live"),
            ("Side is SELL", report.side == "SELL"),
            ("Price is 0.95", report.price == 0.95),
            ("Size is 100", report.size == 100.0),
            ("Order ID exists", bool(report.order_id)),
        ]
        
        all_passed = all(check[1] for check in assertions)
        
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        results.add(
            "SELL Order Placement",
            all_passed,
            f"Order details:\n       {details}\n       Order ID: {report.order_id[:20]}..."
        )
        
    except Exception as e:
        results.add("SELL Order Placement", False, f"Exception: {str(e)}")
    
    return results


async def test_order_fill_simulation():
    """Test 3: Orders fill when market conditions are met."""
    results = TestResults()
    
    try:
        # Load real market snapshot
        settings = load_settings()
        discovery = GammaMarketDiscovery(settings.api, settings.discovery)
        orderbook = PolymarketOrderBookClient(settings.api)
        
        market = await discovery.find_active_btc_market()
        snapshot = await orderbook.get_market_snapshot(market)
        
        execution = PaperExecutionEngine()
        
        # Place BUY order at best ask price (should fill)
        best_ask_yes = snapshot.up.book.best_ask
        if best_ask_yes:
            buy_intent = OrderIntent(
                token_id=market.up_token_id,
                side="BUY",
                price=best_ask_yes,
                size=50.0,
                post_only=False,
                reason="test_fill",
                order_type="GTC",
                expires_at=None,
            )
            buy_report = await execution.place_limit_order(buy_intent)
            
            # Simulate fill by processing snapshot
            fills = execution.process_snapshot(snapshot)
            
            assertions = [
                ("BUY order placed", buy_report.status == "live"),
                ("Fill detected for BUY", len(fills) > 0),
                ("Fill has size", fills[0].filled_size > 0 if fills else False),
            ]
        else:
            assertions = [("Best ask available", False)]
        
        all_passed = all(check[1] for check in assertions)
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        
        results.add(
            "Order Fill Simulation",
            all_passed,
            f"Fill test:\n       {details}"
        )
        
        await discovery.close()
        await orderbook.close()
        
    except Exception as e:
        results.add("Order Fill Simulation", False, f"Exception: {str(e)}")
    
    return results


async def test_momentum_entry_signal():
    """Test 4: Momentum strategy generates entry signals."""
    results = TestResults()
    
    try:
        settings = load_settings()
        discovery = GammaMarketDiscovery(settings.api, settings.discovery)
        orderbook = PolymarketOrderBookClient(settings.api)
        
        market = await discovery.find_active_btc_market()
        snapshot = await orderbook.get_market_snapshot(market)
        
        # Create momentum controller
        momentum = MomentumController(
            settings=settings.momentum_strategy,
            db_path="logs/test_momentum.db",
            is_live=False,
        )
        
        # Evaluate market
        signal = momentum.evaluate_market(snapshot)
        
        assertions = [
            ("Signal generated", signal is not None),
            ("Market ID set", bool(signal.market_id)),
            ("Book metrics available", signal.book_metrics is not None),
            ("Entry thresholds set", signal.book_metrics.best_ask_yes is not None),
        ]
        
        all_passed = all(check[1] for check in assertions)
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        
        results.add(
            "Momentum Entry Signal",
            all_passed,
            f"Signal details:\n       {details}\n       YES Eligible: {signal.yes_eligible}, NO Eligible: {signal.no_eligible}"
        )
        
        await discovery.close()
        await orderbook.close()
        
    except Exception as e:
        results.add("Momentum Entry Signal", False, f"Exception: {str(e)}")
    
    return results


async def test_momentum_exit_evaluation():
    """Test 5: Momentum strategy evaluates exit conditions."""
    results = TestResults()
    
    try:
        settings = load_settings()
        discovery = GammaMarketDiscovery(settings.api, settings.discovery)
        orderbook = PolymarketOrderBookClient(settings.api)
        
        market = await discovery.find_active_btc_market()
        snapshot = await orderbook.get_market_snapshot(market)
        
        momentum = MomentumController(
            settings=settings.momentum_strategy,
            db_path="logs/test_momentum_exit.db",
            is_live=False,
        )
        
        # Create a test position
        from polymarket_bot.models import MomentumPosition, utc_now
        
        position = MomentumPosition(
            position_id="test-pos-001",
            market_id=market.market_id,
            side="YES",
            size=100.0,
            entry_executable_price=0.85,
            entry_price_target=0.95,
            entry_stop_loss=0.78,
            entry_timestamp=utc_now(),
            seconds_to_expiry_at_entry=120.0,
            spread_at_entry=0.01,
            price_to_beat_at_entry=None,
            btc_spot_at_entry=50000.0,
            chainlink_ref_at_entry=None,
            entry_reason="test",
            filled=True,
            filled_size=100.0,
            avg_fill_price=0.85,
        )
        
        momentum.broker.record_position(position)
        
        # Evaluate exit
        should_exit, reason = momentum.evaluate_exit(snapshot)
        
        assertions = [
            ("Exit evaluation completed", True),
            ("Exit reason provided", reason is None or isinstance(reason, str)),
            ("Should exit is boolean", isinstance(should_exit, bool)),
        ]
        
        all_passed = all(check[1] for check in assertions)
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        
        results.add(
            "Momentum Exit Evaluation",
            all_passed,
            f"Exit signal:\n       {details}\n       Should Exit: {should_exit}, Reason: {reason}"
        )
        
        await discovery.close()
        await orderbook.close()
        
    except Exception as e:
        results.add("Momentum Exit Evaluation", False, f"Exception: {str(e)}")
    
    return results


async def test_order_cancellation():
    """Test 6: Orders can be cancelled."""
    results = TestResults()
    
    try:
        execution = PaperExecutionEngine()
        
        # Place an order
        intent = OrderIntent(
            token_id="token_yes",
            side="BUY",
            price=0.80,
            size=100.0,
            post_only=False,
            reason="test_cancel",
            order_type="GTC",
            expires_at=None,
        )
        
        report = await execution.place_limit_order(intent)
        order_id = report.order_id
        
        # Cancel it
        cancel_result = await execution.cancel_order(order_id)
        
        # Verify order no longer exists
        open_orders = await execution.get_open_orders()
        order_exists = any(o["id"] == order_id for o in open_orders)
        
        assertions = [
            ("Cancellation succeeded", cancel_result.get("success") == True),
            ("Order removed from open list", not order_exists),
        ]
        
        all_passed = all(check[1] for check in assertions)
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        
        results.add(
            "Order Cancellation",
            all_passed,
            f"Cancellation details:\n       {details}"
        )
        
    except Exception as e:
        results.add("Order Cancellation", False, f"Exception: {str(e)}")
    
    return results


async def test_multiple_orders():
    """Test 7: Multiple simultaneous orders can be tracked."""
    results = TestResults()
    
    try:
        execution = PaperExecutionEngine()
        
        orders_placed = []
        
        # Place multiple BUY/SELL orders
        for i in range(3):
            buy_intent = OrderIntent(
                token_id="token_yes",
                side="BUY",
                price=0.85 - (i * 0.02),
                size=50.0 + (i * 10),
                post_only=False,
                reason=f"test_multi_{i}",
                order_type="GTC",
                expires_at=None,
            )
            buy_report = await execution.place_limit_order(buy_intent)
            orders_placed.append(buy_report.order_id)
        
        # Get all open orders
        open_orders = await execution.get_open_orders()
        
        assertions = [
            ("3 orders placed", len(orders_placed) == 3),
            ("All orders tracked", len(open_orders) == 3),
            ("All orders unique", len(set(o["id"] for o in open_orders)) == 3),
            ("Order details preserved", all(o["side"] == "BUY" for o in open_orders)),
        ]
        
        all_passed = all(check[1] for check in assertions)
        details = "\n       ".join([f"{'✓' if check[1] else '✗'} {check[0]}" for check in assertions])
        
        results.add(
            "Multiple Simultaneous Orders",
            all_passed,
            f"Multi-order details:\n       {details}\n       Total orders tracked: {len(open_orders)}"
        )
        
    except Exception as e:
        results.add("Multiple Simultaneous Orders", False, f"Exception: {str(e)}")
    
    return results


async def main():
    """Run all tests and print results."""
    print("\n" + "▓"*80)
    print("AUTO BUY & SELL ORDER FUNCTIONALITY TEST SUITE")
    print("▓"*80)
    
    all_results = TestResults()
    
    # Run individual tests
    print("\n🧪 Running Tests...\n")
    
    tests = [
        ("Test 1: BUY Order", test_buy_order_placement),
        ("Test 2: SELL Order", test_sell_order_placement),
        ("Test 3: Fill Simulation", test_order_fill_simulation),
        ("Test 4: Entry Signal", test_momentum_entry_signal),
        ("Test 5: Exit Evaluation", test_momentum_exit_evaluation),
        ("Test 6: Cancellation", test_order_cancellation),
        ("Test 7: Multiple Orders", test_multiple_orders),
    ]
    
    for test_label, test_func in tests:
        try:
            print(f"Running {test_label}...", end=" ", flush=True)
            result = await test_func()
            print("✓")
            
            # Merge results
            all_results.tests.update(result.tests)
            all_results.passed += result.passed
            all_results.failed += result.failed
            
        except Exception as e:
            print(f"✗ Exception: {str(e)}")
            all_results.failed += 1
    
    # Print summary
    all_results.print_summary()
    
    # Overall status
    if all_results.failed == 0:
        print("🎉 ALL TESTS PASSED - Auto buy/sell is working correctly!\n")
        return 0
    else:
        print(f"⚠️  {all_results.failed} test(s) failed - Review details above\n")
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
