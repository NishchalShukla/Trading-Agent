"""
Unit test suite for Nifty F&O Signal Workstation.
Runs completely offline without API keys using standard `unittest` or `pytest`:
    python -m unittest discover -s tests -v
    pytest -v
"""

from datetime import date
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import ai_signal
import candle_analysis
import config
import cost_calculator
import greeks_calculator
import market_data
import paper_trading
import performance
import risk_manager
import signal_logger


class TestCostCalculator(unittest.TestCase):
    def test_deterministic_sl_and_target(self):
        sl, tgt = cost_calculator.compute_deterministic_sl_target(100.0)
        self.assertEqual(sl, 85.0)
        self.assertEqual(tgt, 130.0)

    def test_round_trip_cost_components(self):
        cost = cost_calculator.calculate_trade_cost(premium=100.0, lot_size=65, num_lots=1)
        self.assertEqual(cost["turnover"], 6500.0)
        self.assertEqual(cost["brokerage"], 40.0)
        self.assertGreater(cost["stt"], 0)
        self.assertGreater(cost["gst"], 0)
        self.assertGreater(cost["slippage"], 0)
        self.assertGreater(cost["total_cost"], 100.0)

    def test_affordability_and_probe_sizing(self):
        afford_ok = cost_calculator.can_afford(85.0, 65, budget=15000, num_lots=1)
        self.assertTrue(afford_ok["affordable"])

        afford_no = cost_calculator.can_afford(250.0, 65, budget=10000, num_lots=1)
        self.assertFalse(afford_no["affordable"])

        self.assertEqual(cost_calculator.determine_probe_lots(250.0, 65, 10000, "High"), 0)
        self.assertGreaterEqual(cost_calculator.determine_probe_lots(80.0, 65, 15000, "High"), 1)


class TestGreeksCalculator(unittest.TestCase):
    def test_simplified_delta_signs_and_bounds(self):
        atm_ce = greeks_calculator.simplified_delta(24000, 24000, "CE")
        atm_pe = greeks_calculator.simplified_delta(24000, 24000, "PE")
        self.assertEqual(atm_ce, 0.5)
        self.assertEqual(atm_pe, -0.5)

        itm_pe = greeks_calculator.simplified_delta(23800, 24200, "PE")
        otm_pe = greeks_calculator.simplified_delta(24200, 23800, "PE")
        self.assertLess(itm_pe, -0.5)
        self.assertGreater(otm_pe, -0.5)
        self.assertLess(otm_pe, 0.0)

    def test_days_to_expiry_parsing(self):
        ref = date(2026, 8, 10)
        self.assertEqual(greeks_calculator.days_to_expiry("17AUG26", reference_date=ref), 7)
        self.assertEqual(greeks_calculator.days_to_expiry("10AUG26", reference_date=ref), 0)

    def test_bs_greeks_handles_zero_dte(self):
        if greeks_calculator.MIBIAN_AVAILABLE:
            g = greeks_calculator.bs_greeks(24000, 24000, 0, 15.0, "CE")
            self.assertIsNotNone(g)
            self.assertIn("delta", g)


class TestMarketDataAnalytics(unittest.TestCase):
    def test_instrument_index_lookup(self):
        sample_master = [
            {"symbol": "NIFTY12AUG2624200CE", "token": "45123", "exch_seg": "NFO"},
            {"symbol": "RELIANCE-EQ", "token": "2885", "exch_seg": "NSE"},
        ]
        found = market_data.find_option_token(sample_master, "nifty 12aug26 24200 ce")
        self.assertEqual(found, {"token": "45123", "symbol": "NIFTY12AUG2624200CE"})

    def test_pcr_max_pain_and_liquidity(self):
        chain = [
            {"strike": 24000, "expiry": "12AUG26", "ce_oi": 1000, "pe_oi": 3000, "ce_volume": 250, "pe_volume": 50},
            {"strike": 24100, "expiry": "12AUG26", "ce_oi": 2000, "pe_oi": 2000, "ce_volume": 400, "pe_volume": 500},
            {"strike": 24200, "expiry": "12AUG26", "ce_oi": 4000, "pe_oi": 500,  "ce_volume": 80,  "pe_volume": 300},
        ]
        filtered = market_data.filter_illiquid_strikes(chain, min_volume=100)
        self.assertTrue(filtered[0]["ce_liquid"])
        self.assertFalse(filtered[0]["pe_liquid"])
        self.assertAlmostEqual(market_data.calculate_pcr(chain), round(5500 / 7000, 2))
        self.assertEqual(market_data.calculate_max_pain(chain), 24100)


class TestCandleIndicators(unittest.TestCase):
    def test_rsi_and_ema_and_zero_loss_guard(self):
        rising = pd.Series([24000 + i * 10 for i in range(25)])
        self.assertEqual(candle_analysis.calculate_rsi(rising, period=14), 100.0)
        ema = candle_analysis.calculate_ema(rising, 20)
        self.assertIsNotNone(ema)


class TestRiskPaperAndPerformance(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_portfolio = config.PAPER_PORTFOLIO_FILE
        self.orig_loss_file = risk_manager.DAILY_LOSS_FILE
        self.orig_log_file = signal_logger.LOG_FILE

        config.PAPER_PORTFOLIO_FILE = os.path.join(self.tmpdir.name, "paper_portfolio.json")
        risk_manager.DAILY_LOSS_FILE = os.path.join(self.tmpdir.name, "daily_loss.json")
        signal_logger.LOG_FILE = os.path.join(self.tmpdir.name, "signals.csv")

    def tearDown(self):
        config.PAPER_PORTFOLIO_FILE = self.orig_portfolio
        risk_manager.DAILY_LOSS_FILE = self.orig_loss_file
        signal_logger.LOG_FILE = self.orig_log_file
        self.tmpdir.cleanup()

    def test_risk_validation_and_paper_trade_lifecycle(self):
        raw_signal = {
            "decision": "TRADE",
            "action": "BUY_CE",
            "strike": 24200,
            "expiry": "12AUG26",
            "entry_range_low": 98.0,
            "entry_range_high": 100.0,
            "stop_loss": 50.0,   # Intentionally off — risk_manager must override deterministically
            "target": 200.0,
            "confidence": "Medium",
            "lots_suggested": 1,
            "reasoning": "Breakout above VWAP with OI support",
        }
        chain = [{"strike": 24200, "expiry": "12AUG26", "ce_liquid": True, "pe_liquid": True}]

        validated = risk_manager.validate_signal(raw_signal, budget=20000, option_chain=chain)
        self.assertTrue(validated["approved"])
        sig = validated["signal"]
        self.assertEqual(sig["stop_loss"], 85.0)
        self.assertEqual(sig["target"], 130.0)

        # Execute virtual trade & log to CSV
        trade = paper_trading.execute_paper_trade(sig, nifty_spot=24210)
        self.assertIsNotNone(trade)
        signal_logger.log_signal(sig, nifty_spot=24210, trade_id=trade["trade_id"])

        # Simulate +20% unrealized move -> trailing SL should ratchet up at least to breakeven
        upd = paper_trading.update_position(current_option_price=123.0, current_spot=24260)
        self.assertEqual(upd["status"], "OPEN")
        self.assertGreaterEqual(upd["trade"]["current_sl"], trade["entry_price"])

        # Simulate target hit -> auto-close & sync to signals.csv
        hit = paper_trading.update_position(current_option_price=135.0, current_spot=24300)
        self.assertEqual(hit["status"], "TARGET_HIT")

        closed = paper_trading.get_closed_trades()
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["outcome"], "WIN")

        journal = signal_logger.get_trade_journal()
        self.assertEqual(len(journal), 1)
        self.assertEqual(journal[0]["outcome"], "WIN")

        metrics = performance.calculate_metrics(closed)
        self.assertEqual(metrics["total_trades"], 1)
        self.assertEqual(metrics["wins"], 1)
        self.assertGreater(metrics["total_pnl_after_costs"], 0)

    def test_risk_blocks_illiquid_and_daily_loss_breach(self):
        illiquid_chain = [{"strike": 24500, "expiry": "12AUG26", "ce_liquid": False, "pe_liquid": True}]
        sig = {
            "decision": "TRADE",
            "action": "BUY_CE",
            "strike": 24500,
            "expiry": "12AUG26",
            "entry_range_low": 80.0,
            "entry_range_high": 80.0,
            "lots_suggested": 1,
        }
        res = risk_manager.validate_signal(sig, budget=20000, option_chain=illiquid_chain)
        self.assertFalse(res["approved"])
        self.assertIn("illiquid", res["reason"])

        risk_manager.record_loss(config.DAILY_LOSS_LIMIT + 100)
        liquid_chain = [{"strike": 24500, "expiry": "12AUG26", "ce_liquid": True, "pe_liquid": True}]
        res2 = risk_manager.validate_signal(sig, budget=20000, option_chain=liquid_chain)
        self.assertFalse(res2["approved"])
        self.assertIn("daily loss limit", res2["reason"])


class TestAISignalOrchestrator(unittest.TestCase):
    @patch("ai_signal.run_trade_agent")
    @patch("ai_signal.run_fundamental_agent")
    @patch("ai_signal.run_technical_agent")
    @patch("ai_signal.time.sleep", return_value=None)
    def test_multi_agent_desk_orchestration(self, _mock_sleep, mock_tech, mock_fund, mock_trade):
        mock_tech.return_value = {"technical_bias": "Bullish", "confidence": "High"}
        mock_fund.return_value = {"fundamental_bias": "Bullish", "confidence": "Medium"}
        mock_trade.return_value = {"decision": "WAIT", "reasoning": "Awaiting 24250 breakout", "confidence": "Medium"}

        out = ai_signal.get_decision(
            market_data={"spot_data": {"spot": 24200}, "option_chain": []},
            technical_data={},
            global_data={},
            news_text="",
            fii_dii_data={},
            budget=15000,
            position=None,
            multi_agent=True,
        )
        self.assertEqual(out["_mode"], "scanning")
        self.assertEqual(out["decision"], "WAIT")
        self.assertEqual(out["_tech_report"]["technical_bias"], "Bullish")
        self.assertEqual(out["_fund_report"]["fundamental_bias"], "Bullish")


if __name__ == "__main__":
    unittest.main()
