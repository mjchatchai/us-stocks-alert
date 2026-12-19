# SMA1440 — US Stocks Scanner Bot

พอร์ตจาก Pine Script v5: **"SMA 1440-720-55-20 + Fib 1.618 + LQ + D&S (200)"**

## โครงสร้างไฟล์
- `config/config.json` — ตั้งค่าเงินทุน, ความเสี่ยง, รายชื่อหุ้น (`universe`), พารามิเตอร์ Indicator และเก็บสถานะ `active_positions` / `trade_history`
- `src/indicators.py` — คำนวณ SMA 20/55/200/720/1440, MTF SMA (`1d`, `lookahead_off`), Fib Extension 161.8%, จุดเข้า SMA 1440/720, Liquidity (Equal H/L), Demand & Supply Zones (200 แท่ง) และ Alerts
- `src/risk_manager.py` — คำนวณขนาดไม้ (รองรับทั้ง **LONG** และ **SHORT**) จำกัดความเสี่ยงต่อไม้และสัดส่วนเงินทุนสูงสุด
- `src/exit_tracker.py` — ติดตามออเดอร์เปิด (SL ที่ Swing / TP ที่ SMA 20 / Max holding bars) พร้อมส่งออกฟิลด์ `pnl_r`, `pnl_pct`, `r_multiple`
- `src/chart_generator.py` — สร้างกราฟ Dark Mode พร้อมเส้น SMA, Fib 1.618, LQ, กล่อง D&S และเส้น Entry/SL/TP
- `src/dashboard_builder.py` — สร้างหน้า Dashboard ที่ `SMA1440/docs/index.html`
- `src/telegram_notifier.py` — ส่งแจ้งเตือนและรูปกราฟผ่าน Telegram (รองรับ Mock mode เมื่อยังไม่ได้ใส่ Token)
- `src/main.py` — ตัวรันหลัก (บันทึก `config.json` แบบ Atomic)

## การ Mapping จาก Pine Script
| ส่วนใน Pine Script | การทำงานใน Python |
|---|---|
| 1. SMA 1440 / 720 / 55 / 20 / 200 | `rolling(len).mean()` บนแท่ง `1h` (`period="730d"`) |
| 2. Multi-TF SMA | ดึง TF `1d` (`period="10y"`) และ align แบบ `merge_asof(..., direction="backward")` หลัง `shift(1)` เพื่อกัน lookahead |
| 3. Fib Extension 161.8% | Swing High/Low 50 แท่ง, ตรวจการ cross/pierce ของ Low (Long) และ High (Short) |
| 4. Entry SMA 1440/720 + SL/TP | แตะ/ตัด SMA 1440 หรือ 720 เทียบ `close` กับ `SMA 200` (LONG/SHORT), SL = Swing 10 แท่ง, TP = SMA 20 |
| 5. Liquidity (LQ) | Pivot High/Low (`pivot_len=5`) และเทียบ Equal H/L ในระยะ `0.15%` |
| 6. Demand & Supply (200) | หาแท่ง Impulse ที่ `abs(close-open) > ATR(14) * 1.8` ย้อนหลัง 200 แท่ง |
| 7. Alerts | `near_sma200_before_major`, `alert_sma_major`, `alert_mtf_sma`, `alert_entry_all` |

## วิธีรัน
```powershell
python -m SMA1440.src.main
```
หรือดับเบิลคลิก `SMA1440\run_sma1440.bat`

## GitHub Actions Secrets (ไม่บังคับ หากไม่ตั้งจะใช้ `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` เดิม)
- `SMA1440_TELEGRAM_TOKEN`
- `SMA1440_TELEGRAM_CHAT_ID`
