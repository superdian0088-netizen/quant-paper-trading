# quant-lab — 公開資料研究、離線回放、紙上交易（PAPER ONLY）

Owner: 鼎筌 王 ｜ 時區：Asia/Taipei（ledger 內時間一律 UTC，報表顯示台北時間）
**本專案不持有任何交易所 / Polymarket 帳號或金鑰，不送出任何訂單。Polymarket 對台灣為 close-only，不做任何地區限制繞過。**

## 一鍵指令
```bash
cd /workspace/quant-lab
./start.sh                       # 啟動 watchdog（自動拉起 / 重啟 3 個引擎）
./stop.sh                        # 停止
./venv/bin/python health.py      # 健康檢查：程序、心跳、凍結雜湊、錯誤數
./venv/bin/python report.py      # 帳本摘要（淨損益、算術/幾何月均、回撤、勝率、Brier、對照基準、缺資料期間）
./venv/bin/python src/manifest.py      # 重建資料清單（每小時 :30 由 watchdog 自動跑）
./venv/bin/python src/source_check.py  # 重測所有資料來源
```
Box 重開機後程序不會自動恢復（box 沒有 cron/systemd）：重開後跑 `./start.sh`，缺席期間會在 report 的 missing-data gaps 中列出，不補資料。

## 三個榜（彼此不混算）
| 榜 | 引擎 | 設定 / 凍結 | 本金 | 頻率 |
|---|---|---|---|---|
| A 天氣 Polymarket 每日最高溫 | `src/wx_collector.py` | `config/wx_v1.json` / `FREEZE_wx_v1.json` | 每策略 100 USDT | 每 10 分鐘 |
| B 加密主榜 Binance USDT-M | `src/crypto_paper.py` | `config/crypto_v1.json` / `FREEZE_crypto_v1.json` | 每策略 1000 USDT（另記 100U 可行性） | 每小時 hh:01:30 UTC |
| C 激進 sleeve（獨立） | `src/crypto_aggr.py` | `config/crypto_aggr_v1.json` / `FREEZE_crypto_aggr_v1.json` | 每策略 1000 USDT | 每小時 hh:02:30 UTC |

前瞻視窗：2026-12-07T16:00Z → 2027-01-07T16:00Z（＝台北 2026-12-08 00:00 → 2027-01-08 00:00）。
凍結：`src/freeze.py` 對 config + 程式 + 校準參數取 SHA256；引擎每輪比對，任何檔案變動 → 停止紙上交易（只收資料）。要改規則必須開新版本（如 wx_v2），不覆寫舊版。

## A 天氣榜規則（wx_v1）
- 市場：Gamma API 全部 `highest-temperature-in-<city>-on-<date>` 事件中以 METAR 結算的 48 城（排除以香港天文台結算的香港）。主城（single-city 對照）：london（EGLC）。
- 結算規則（已從每個市場說明逐字核對）：指定機場站 routine METAR（SPECI 不算）；用 RMK 的 T 群組（十分之一 °C），沒有時用本文整數 °C；以測站當地日界（含夏令時）；°F 市場以 °C×9/5+32 換算；四捨五入「.5 進位」；來源 aviationweather.gov，備援 Weather Underground。
- 模型 CAL：Open-Meteo best_match 當地日最高溫 + 各站偏差（previous-runs day1/day2 vs IEM METAR，2026-09-01～12-06 擬合）；σ = max(站殘差 SD, GFS+ECMWF 系集 SD, 0.7°C)；當日事件以已觀測最高溫截斷：final = max(obs_max, N(剩餘時段預報+偏差, σ))。RAW：無偏差校正、σ = max(系集 SD, 0.5)。
- 進場：edge = p_model(side) − (ask + 0.01·p·(1−p)) ≥ 8pp，並以吃單 VWAP 複核；YES/NO 皆可；價格 0.02–0.95；每事件每策略最多 1 筆；1/4 Kelly、單筆上限 6% 淨值、未平倉總曝險上限 60%；最小 5 股且 ≥ $1；持有至官方結算。
- 策略：NOBET（現金）、CAL_8PP（lead 0/1）、CAL_8PP_L0（只做當日）、RAW_8PP（未校準對照）、FAV_D1_CONTROL（D-1 當地 18:00 買市場最熱門區間，價格 0.35–0.70，3% 淨值）。市場隱含機率（中價正規化）作 Brier 基準。
- 每次掃描寫入：所有 token 的 bid/ask、前 10 檔深度、book 時戳與 hash（`data/wx/snapshots`），每個區間的模型機率與輸入（`data/wx/forecasts`）。

## B 加密主榜（crypto_v1）
- 宇宙：當下 TRADING、COIN 類 USDT 永續、上市 ≥120 天、排除穩定幣/金價，依前 30 個完整日成交額排名（動態，不用固定名單）。
- MOM90_M：月初（+開始時建倉）top-20，90 日報酬前 4 多 / 後 4 空，每腿 12.5%，毛 1x。
- RSJ_M：月度 top-20，720 根 1h K 算 RSJ，做多最低 3、做空最高 3，毛 1x。
- MOMFIP_W：每週一 01:00 UTC top-30，rank(21 日報酬)+rank(低 FIP ID)，2 多 2 空，毛 1x。
- 基準：BTC_HOLD（1x 永續含資金費）、CASH。
- 成本：taker 5bp + 吃 bid/ask + 額外 2bp 滑價；實際資金費逐筆入帳；report 另列 2× 成本壓力權益。
- Kill switch：日內權益 −8% → 全平並寫入 `logs/HALT_<策略>`（需人工刪除才恢復）；單腿虧損 ≥4% 淨值 → 平該腿。

## C 激進 sleeve（crypto_aggr_v1，獨立榜，可能爆倉）
- AGG_XSMOM_3X：每週一 top-30，21 日報酬 3 多 3 空，毛 3x。
- AGG_BTCETH_TREND_5X：每日 00:00 UTC，BTC/ETH 各 2.5x，收盤 > SMA50 做多否則做空。
- AGG_TOPMOVERS_SC：每日，排名 30 名以外但 30 日成交額 ≥ $50M 的小幣，7 日漲幅前 3 名各 1x 做多；單腿 −15% 停損（以 1h 低點判斷，成交價再差 0.5%）；小幣滑價 15bp。
- 強平模型：每策略全倉，每小時用各持倉 1h 高低點同時取最壞值；權益 ≤ 維持保證金（BTC/ETH 1%、其他 2.5%）→ 強平，扣 1.25% 清算費，策略終止（BLOWN）並記錄在 `ledgers/aggr_events.csv`。

## 實盤升級路徑（2027 年 1 月中目標，本次未啟用）
`src/execution.py` 是 paper / demo / live 共用的執行層：
1. `plan_basket()`：依數量步長取整、先減倉後開倉。
2. `pretrade_check()`：**整組**檢查（每腿最小下單額 / 最小數量、毛槓桿、保證金餘額），任何一腿不合格 → 整次調倉放棄、保留舊倉（避免「先平舊倉才發現新組合下不了」）。
3. `client_order_id()`：由 策略|調倉ID|幣|序號 決定的固定 ID → 重送不會重複成交。
4. `OrderJournal`：送單前先寫 INTENT（fsync），回應後寫結果；重啟時 `reconcile()` 以 client order ID 查單，已成交的不重送，狀態不明的先查再決定。
5. `RiskGuard`：日虧與單腿虧損 kill switch。
6. `CcxtAdapter`（Binance USDM / Bitget，demo 用 sandbox）：需同時具備 config `execution.mode`、環境變數金鑰（QL_BINANCE_KEY/SECRET 等，絕不寫入檔案或對話）、以及使用者手動建立的 `logs/ARMED_demo|live` 才會啟動，否則直接拒絕。
切換步驟：開新版本 config（例如 crypto_v2，mode=demo）→ 凍結 → 先跑交易所 demo/testnet 至少 1–2 週並比對 paper 帳本 → 再另外安排、明確批准後才考慮 live。金鑰只開交易、不開提領，綁 IP 白名單。

## 帳本格式（CSV，UTC ISO8601 時間）
- `ledgers/wx_trades.csv`：trade_id, strategy, config_sha256, decision_ts_utc, book_ts_utc, event_slug, city, station, local_date, lead_days, bucket, side, token_id, model_p, mid, best_ask, vwap, fee_per_share, cost_per_share, edge, kelly_f, target_stake, shares, cost_usd, unfilled_usd, cash_after, rule
- `ledgers/wx_trade_closes.csv`：trade_id, strategy, settle_ts_utc, event_slug, bucket, side, official_winner, metar_value, metar_winner, won, shares, cost_usd, payout, pnl, cash_after
- `ledgers/wx_skips.csv`（符合門檻但未下的原因：open_exposure_cap / below_min_size_or_depth / insufficient_cash / fav_price_out_of_band）
- `ledgers/wx_equity.csv`：ts_utc, strategy, cash, open_cost, open_mark_bid, equity_mark, n_open
- `ledgers/wx_resolutions.csv`、`wx_scans.csv`、`wx_tracked.json`、`wx_state.json`
- `ledgers/crypto_fills.csv` / `aggr_fills.csv`：fill_id(=client order id), strategy, config_sha256, ts_utc, rebalance_id, symbol, side, qty, ref_bid, ref_ask, fill_price, notional, fee, slippage_cost, target_weight, reason
- `ledgers/crypto_equity.csv` / `aggr_equity.csv`：ts_utc, strategy, cash, upnl, equity, gross_exposure, net_exposure, n_pos, funding_cum, fees_cum, slip_cum
- `ledgers/crypto_funding.csv`、`crypto_signals.csv`（含 feasible_at_100u）、`crypto_orders.jsonl`（訂單日誌）、`aggr_events.csv`（STOP / LIQUIDATED_BLOWN / PRETRADE_ABORT）
- 原始快照：`data/wx/snapshots/date=YYYY-MM-DD/<ts>.parquet`、`data/wx/forecasts/...`
- 清單：`manifest/source_access.json`（來源實測）、`manifest/data_manifest.json`（檔案 sha256、每日分區雜湊）

## 研究與回放（非前瞻，標示為已用資料）
- `src/calibrate.py`：站點偏差/殘差（`calib/params_dev.json` 用 9/1–11/15；`params_live.json` 用 9/1–12/6）。
- `src/wx_replay.py`：以 CLOB prices-history（只有中價、沒有深度）回放 D-1 當地 18:00 的模型 vs 市場。結果見下方與 `calib/replay_*`。
- `src/hist_download.py` + `src/hist_screen.py`：data.binance.vision 全部 USDT 永續（含已下架）日 K 與資金費，做歷史篩選。

## 已知限制
- 30 天前瞻樣本小，不足以宣稱任何優勢；天氣榜同一天的城市彼此相關。
- 紙上成交假設當下 book 可吃到；report 未來會加「下一次快照價格」的延遲敏感度。
- Polymarket 價格歷史無深度，回放只能作指示。
- 沒有 LLM（Grok / Codex）篩選臂：要公平比較，AI 必須在同一時間、同一輸入下即時決策並寫入帳本，事後挑選不算。

## 已完成的回放 / 歷史篩選結果（全部屬於「已用過的歷史」，不是前瞻證據）
天氣回放（D-1 當地 18:00，CLOB 歷史中價，無深度；假設半價差 0.01 + 手續費）：
| 期間 | 事件數 | Brier 模型 | Brier 市場 | 8pp 規則指示性交易 | 每 $1 平均報酬 |
|---|---|---|---|---|---|
| 2026-11-16..12-05（參數用 9/1–11/15 擬合，參數層面為樣本外） | 960 | 0.0706 | 0.0553 | 2,940 | −29.7% |
| 2026-09-15..11-15（樣本內參數） | 2,953 | 0.0699 | 0.0579 | 8,685 | −22.5% |
自算 METAR 結算 vs 官方結果一致率 99.0% / 98.7%。市場最熱門區間在 11–12 月看似 +4.4%/$，但在 9–11 月未能複製（−1.5%/$ ±3.9%）→ 只當作對照組。
加密歷史篩選（`hist/screen_results.csv`，data.binance.vision 935 個 USDT 永續含已下架，2× 成本壓力，結果見該檔）。
