const pollIntervalMs = window.SIMULATOR_POLL_INTERVAL_MS || 1500;

const elements = {
  bankrollInput: document.getElementById("virtual-bankroll"),
  startButton: document.getElementById("start-button"),
  stopButton: document.getElementById("stop-button"),
  formMessage: document.getElementById("form-message"),
  runningStatus: document.getElementById("running-status"),
  lastAction: document.getElementById("last-action"),
  cashBalance: document.getElementById("cash-balance"),
  equity: document.getElementById("equity"),
  realizedPnl: document.getElementById("realized-pnl"),
  unrealizedPnl: document.getElementById("unrealized-pnl"),
  tradeCount: document.getElementById("trade-count"),
  winRate: document.getElementById("win-rate"),
  skipReason: document.getElementById("skip-reason"),
  marketQuestion: document.getElementById("market-question"),
  marketSlug: document.getElementById("market-slug"),
  spotPrice: document.getElementById("spot-price"),
  reservedCash: document.getElementById("reserved-cash"),
  positionState: document.getElementById("position-state"),
  positionSide: document.getElementById("position-side"),
  positionSize: document.getElementById("position-size"),
  positionPrices: document.getElementById("position-prices"),
  positionOutcomeLabel: document.getElementById("position-outcome-label"),
  positionThesis: document.getElementById("position-thesis"),
  equityDelta: document.getElementById("equity-delta"),
  equityChart: document.getElementById("equity-chart"),
  equityLine: document.getElementById("equity-line"),
  equityArea: document.getElementById("equity-area"),
  equityChartEmpty: document.getElementById("equity-chart-empty"),
  tradeSummary: document.getElementById("trade-summary"),
  tradeHistory: document.getElementById("trade-history"),
  eventsList: document.getElementById("events-list"),
};

function formatMoney(value) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  }).format(value || 0);
}

function formatPercent(value) {
  return `${(value || 0).toFixed(1)}%`;
}

function formatNumber(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  return Number(value).toFixed(0);
}

function formatProbability(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  return `${(Number(value) * 100).toFixed(1)}%`;
}

function formatOutcomeMove(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "-";
  }
  const probabilityPoints = Number(value) * 100;
  return `${probabilityPoints >= 0 ? "+" : ""}${probabilityPoints.toFixed(1)} pts`;
}

function buildOutcomeLabel(label, buyPrice, sellPrice) {
  if (!label || buyPrice === null || buyPrice === undefined) {
    return "-";
  }
  const totalOutcome = sellPrice - buyPrice;
  return `Buy ${label} on ${formatProbability(buyPrice)}, sell ${label} on ${formatProbability(sellPrice)}, total outcome ${formatOutcomeMove(totalOutcome)}`;
}

function setPnlClass(node, value) {
  node.classList.remove("positive", "negative");
  if (value > 0) node.classList.add("positive");
  if (value < 0) node.classList.add("negative");
}

function updateStatusBadge(running) {
  elements.runningStatus.textContent = running ? "Running" : "Idle";
  elements.runningStatus.classList.toggle("live", running);
  elements.runningStatus.classList.toggle("idle", !running);
}

function updateSkipBadge(skipReason) {
  const badge = elements.skipReason;
  badge.className = "inline-badge";
  if (!skipReason) {
    badge.textContent = "No dangerous skip";
    return;
  }
  badge.textContent = skipReason;
  if (skipReason.includes("dangerous")) {
    badge.classList.add("bad");
  } else {
    badge.classList.add("warn");
  }
}

function updatePosition(position) {
  if (!position) {
    elements.positionState.textContent = "None";
    elements.positionSide.textContent = "-";
    elements.positionSize.textContent = "-";
    elements.positionPrices.textContent = "-";
    elements.positionOutcomeLabel.textContent = "-";
    elements.positionThesis.textContent = "-";
    return;
  }
  elements.positionState.textContent = position.status || "Open";
  elements.positionSide.textContent = position.label || "-";
  elements.positionSize.textContent = `${position.size ?? "-"}`;
  elements.positionPrices.textContent = `${position.entry_price?.toFixed?.(4) ?? position.entry_price} / ${position.target_price?.toFixed?.(4) ?? position.target_price} / ${position.stop_price?.toFixed?.(4) ?? position.stop_price}`;
  elements.positionOutcomeLabel.textContent = buildOutcomeLabel(
    position.label,
    position.entry_price,
    position.target_price,
  );
  elements.positionThesis.textContent = position.thesis || "-";
}

function renderEquityCurve(points, virtualBankroll) {
  if (!points || points.length < 2) {
    elements.equityLine.setAttribute("d", "");
    elements.equityArea.setAttribute("d", "");
    elements.equityChartEmpty.style.display = "flex";
    elements.equityDelta.textContent = "Flat";
    elements.equityDelta.className = "inline-badge";
    return;
  }

  const width = 640;
  const height = 220;
  const padding = 18;
  const equities = points.map((point) => point.equity || 0);
  const minValue = Math.min(...equities);
  const maxValue = Math.max(...equities);
  const range = Math.max(maxValue - minValue, 1);
  const stepX = (width - padding * 2) / Math.max(points.length - 1, 1);

  const coordinates = points.map((point, index) => {
    const x = padding + index * stepX;
    const normalized = (point.equity - minValue) / range;
    const y = height - padding - normalized * (height - padding * 2);
    return [x, y];
  });

  const linePath = coordinates
    .map(
      ([x, y], index) =>
        `${index === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`,
    )
    .join(" ");
  const areaPath = `${linePath} L${(width - padding).toFixed(2)},${(height - padding).toFixed(2)} L${padding.toFixed(2)},${(height - padding).toFixed(2)} Z`;

  elements.equityLine.setAttribute("d", linePath);
  elements.equityArea.setAttribute("d", areaPath);
  elements.equityChartEmpty.style.display = "none";

  const delta =
    (equities[equities.length - 1] || 0) -
    (virtualBankroll || equities[0] || 0);
  elements.equityDelta.textContent = `${delta >= 0 ? "+" : ""}${formatMoney(delta)}`;
  elements.equityDelta.className = "inline-badge";
  elements.equityDelta.classList.add(
    delta > 0 ? "good" : delta < 0 ? "bad" : "warn",
  );
}

function renderTradeHistory(trades) {
  if (!trades || trades.length === 0) {
    elements.tradeSummary.textContent = "No closed trades";
    elements.tradeSummary.className = "inline-badge";
    elements.tradeHistory.innerHTML =
      '<p class="empty-state">No trades closed yet.</p>';
    return;
  }

  const wins = trades.filter((trade) => trade.pnl >= 0).length;
  elements.tradeSummary.textContent = `${trades.length} closed / ${wins} wins`;
  elements.tradeSummary.className = "inline-badge good";

  elements.tradeHistory.innerHTML = trades
    .slice(0, 12)
    .map((trade) => {
      const closedAt = new Date(trade.closed_at).toLocaleTimeString();
      const pnlClass = trade.pnl >= 0 ? "positive" : "negative";
      return `
        <article class="trade-row">
          <div class="trade-main">
            <span class="trade-kicker">${trade.setup || "strategy trade"}</span>
            <span class="trade-title">${trade.label} on ${trade.market_slug || trade.market_id}</span>
            <span class="trade-plan">${buildOutcomeLabel(trade.label, trade.entry_price, trade.exit_price)}</span>
            <span class="trade-subcopy">${trade.thesis}</span>
            <div class="trade-account-stats">
              <span>Cash after ${formatMoney(trade.cash_balance_after)}</span>
              <span>Reserved cash ${formatMoney(trade.reserved_cash_after)}</span>
              <span>Success rate ${formatPercent(trade.success_rate_after)}</span>
            </div>
          </div>
          <div class="trade-meta">
            <strong>${formatNumber(trade.size)}</strong>
            <span>Size</span>
            <span>${closedAt}</span>
          </div>
          <div class="trade-prices">
            <strong>${trade.entry_price.toFixed(4)} → ${trade.exit_price.toFixed(4)}</strong>
            <span>Entry / Exit</span>
            <span>${trade.outcome}</span>
          </div>
          <div class="trade-pnl ${pnlClass}">
            <strong>${formatMoney(trade.pnl)}</strong>
            <span>PnL</span>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderEvents(events) {
  if (!events || events.length === 0) {
    elements.eventsList.innerHTML = '<p class="empty-state">No events yet.</p>';
    return;
  }

  elements.eventsList.innerHTML = events
    .slice(0, 20)
    .map((event) => {
      const timestamp = new Date(event.timestamp).toLocaleTimeString();
      return `
        <article class="event-item">
          <div class="event-meta">
            <span>${event.type}</span>
            <span>${timestamp}</span>
          </div>
          <div class="event-message">${event.message}</div>
        </article>
      `;
    })
    .join("");
}

function applyState(state) {
  updateStatusBadge(state.running);
  elements.lastAction.textContent = state.last_action || "idle";
  elements.cashBalance.textContent = formatMoney(state.cash_balance);
  elements.equity.textContent = formatMoney(state.equity);
  elements.realizedPnl.textContent = formatMoney(state.realized_pnl);
  elements.unrealizedPnl.textContent = formatMoney(state.unrealized_pnl);
  setPnlClass(elements.realizedPnl, state.realized_pnl);
  setPnlClass(elements.unrealizedPnl, state.unrealized_pnl);
  elements.tradeCount.textContent = `${state.trade_count || 0}`;
  const wins = state.win_count || 0;
  const losses = state.loss_count || 0;
  const total = wins + losses;
  elements.winRate.textContent = formatPercent(
    total ? (wins / total) * 100 : 0,
  );
  updateSkipBadge(state.latest_skip_reason);
  elements.marketQuestion.textContent =
    state.current_market_question || "Waiting for session start";
  elements.marketSlug.textContent = state.current_market_slug || "-";
  elements.spotPrice.textContent = state.current_spot_price
    ? formatMoney(state.current_spot_price)
    : "-";
  elements.reservedCash.textContent = formatMoney(state.reserved_cash);
  updatePosition(state.open_position);
  renderEquityCurve(state.equity_curve, state.virtual_bankroll);
  renderTradeHistory(state.trade_history);
  renderEvents(state.recent_events);
}

async function fetchState() {
  const response = await fetch("/api/simulator/state");
  const state = await response.json();
  applyState(state);
}

async function startSimulation() {
  const virtualBankroll = Number(elements.bankrollInput.value);
  elements.formMessage.textContent = "Starting simulation...";
  const response = await fetch("/api/simulator/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ virtual_bankroll: virtualBankroll }),
  });

  if (!response.ok) {
    const error = await response.json();
    elements.formMessage.textContent =
      error.detail || "Failed to start simulation.";
    return;
  }

  const state = await response.json();
  elements.formMessage.textContent = `Simulation started with ${formatMoney(virtualBankroll)}.`;
  applyState(state);
}

async function stopSimulation() {
  elements.formMessage.textContent = "Stopping simulation...";
  const response = await fetch("/api/simulator/stop", { method: "POST" });
  const state = await response.json();
  elements.formMessage.textContent = "Simulation stopped.";
  applyState(state);
}

elements.startButton.addEventListener("click", () => {
  startSimulation().catch((error) => {
    console.error(error);
    elements.formMessage.textContent = "Start failed. Check the server logs.";
  });
});

elements.stopButton.addEventListener("click", () => {
  stopSimulation().catch((error) => {
    console.error(error);
    elements.formMessage.textContent = "Stop failed. Check the server logs.";
  });
});

fetchState().catch(console.error);
window.setInterval(() => {
  fetchState().catch(console.error);
}, pollIntervalMs);

// ============================================================================
// MOMENTUM STRATEGY MONITORING
// ============================================================================

async function loadMomentumConfig() {
  try {
    const resp = await fetch("/api/v1/strategy/config");
    const cfg = await resp.json();
    document.getElementById("momentum-entry").textContent =
      cfg.entry_threshold.toFixed(2);
    document.getElementById("momentum-target").textContent =
      cfg.target_exit_threshold.toFixed(2);
    document.getElementById("momentum-stop").textContent =
      cfg.stop_loss_threshold.toFixed(2);
  } catch (e) {
    console.error("Failed to load momentum config:", e);
  }
}

async function loadMomentumPerformance() {
  try {
    const resp = await fetch("/api/v1/strategy/performance");
    const perf = await resp.json();

    const list = document.getElementById("momentum-performance-list");
    const html = `
      <div><dt>Total Trades</dt><dd>${perf.total_trades}</dd></div>
      <div><dt>Target Hits</dt><dd>${perf.target_hits}</dd></div>
      <div><dt>Stop Losses</dt><dd>${perf.stop_losses}</dd></div>
      <div><dt>Forced Exits</dt><dd>${perf.forced_exits}</dd></div>
      <div><dt>Win Rate</dt><dd>${formatPercent(perf.win_rate * 100)}</dd></div>
      <div><dt>Total PnL</dt><dd>${formatMoney(perf.total_pnl_usd)}</dd></div>
    `;
    list.innerHTML = html;

    const successRate =
      (perf.reached_target_before_forced / perf.total_trades) * 100 || 0;
    document.getElementById("success-rate-value").textContent =
      `${successRate.toFixed(1)}%`;
    document.getElementById("success-rate-badge").textContent =
      `${perf.reached_target_before_forced}/${perf.total_trades}`;
  } catch (e) {
    console.error("Failed to load momentum performance:", e);
  }
}

document
  .getElementById("momentum-backtest-btn")
  ?.addEventListener("click", async () => {
    const btn = document.getElementById("momentum-backtest-btn");
    const msg = document.getElementById("momentum-message");
    btn.disabled = true;
    msg.textContent = "Running backtest...";

    try {
      const resp = await fetch("/api/v1/backtest/run", { method: "POST" });
      const results = await resp.json();
      msg.innerHTML = `
      <strong>✓ Backtest Complete</strong><br>
      Success rate: ${(results.success_rate_85_to_95_before_forced_exit * 100).toFixed(1)}% |
      Total PnL: ${formatMoney(results.total_pnl_usd)} |
      Win rate: ${(results.win_rate * 100).toFixed(1)}%
    `;
      loadMomentumPerformance();
    } catch (e) {
      console.error("Backtest failed:", e);
      msg.textContent = "Backtest failed. Check logs.";
    } finally {
      btn.disabled = false;
    }
  });

// Load momentum data on startup
loadMomentumConfig();
loadMomentumPerformance();
window.setInterval(loadMomentumPerformance, 30000); // Refresh every 30s
