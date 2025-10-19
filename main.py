import requests
from datetime import datetime, timezone
import cv2
import numpy as np
from playwright.async_api import async_playwright
import asyncio

# ===================== JUPITER & DEXSCREENER INFO =====================
TOKEN_API = "https://lite-api.jup.ag/tokens/v2/search"
HEADERS = {"User-Agent": "Mozilla/5.0"}
CHAIN = "solana"
DEX_API_BASE = "https://api.dexscreener.com"

def format_number(n):
    if n in ["N/A", None]:
        return "N/A"
    try:
        n = float(n)
        if n >= 1_000_000_000:
            return f"{n/1_000_000_000:.2f}B"
        elif n >= 1_000_000:
            return f"{n/1_000_000:.2f}M"
        elif n >= 1_000:
            return f"{n/1_000:.2f}K"
        elif n < 0.01:
            return f"{n:.6f}"
        else:
            return f"{n:.4f}"
    except:
        return str(n)

def timestamp_to_date(ts):
    try:
        return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    except:
        return "N/A"

def token_age(created_ts):
    try:
        created_dt = datetime.fromtimestamp(created_ts / 1000, tz=timezone.utc)
        now = datetime.now(timezone.utc)
        delta = now - created_dt
        minutes = int(delta.total_seconds() / 60)
        hours = int(delta.total_seconds() / 3600)
        days = delta.days
        months = days // 30
        years = days // 365
        if minutes < 60:
            return f"{minutes} minutes"
        elif hours < 24:
            return f"{hours} hours"
        elif days < 30:
            return f"{days} days"
        elif months < 12:
            return f"{months} months"
        else:
            return f"{years} years"
    except:
        return "N/A"

def fetch_jupiter_token_info(mint_address):
    resp = requests.get(f"{TOKEN_API}?query={mint_address}", headers=HEADERS)
    if resp.status_code != 200:
        return None
    data = resp.json()
    return data[0] if data else None

def fetch_dex_info(token_address):
    url = f"{DEX_API_BASE}/token-pairs/v1/{CHAIN}/{token_address}"
    resp = requests.get(url)
    if resp.status_code != 200 or not resp.json():
        return None
    pair = resp.json()[0]
    extra_info = {}
    created_ts = pair.get("pairCreatedAt")
    extra_info['pair_address'] = pair.get("pairAddress")
    extra_info['pair_created_at'] = timestamp_to_date(created_ts)
    extra_info['token_age'] = token_age(created_ts)
    extra_info['quote_token_logo'] = pair.get("quoteToken", {}).get("logo")
    extra_info['transactions'] = pair.get("txns", {})
    extra_info['price_change'] = pair.get("priceChange", {})
    extra_info['volume'] = pair.get("volume", {})

    txns = pair.get("txns", {})
    buys_total = sum(txns.get(i, {}).get('buys', 0) for i in ["h24","h6","h1"])
    sells_total = sum(txns.get(i, {}).get('sells', 0) for i in ["h24","h6","h1"])
    extra_info['honeypot'] = False if buys_total and sells_total else True
    extra_info['swap_ok'] = True if buys_total and sells_total else False

    liquidity_usd = pair.get('liquidity', {}).get('usd') or 0
    market_cap = pair.get('marketCap') or 0
    extra_info['liq_vs_marketcap_percent'] = (liquidity_usd / market_cap * 100) if market_cap else 0

    return extra_info

# ===================== PLAYWRIGHT CHART CAPTURE =====================
async def capture_chart(token_mint, filename="chart.png"):
    url = f"https://dexscreener.com/solana/{token_mint}?embed=1&theme=dark"
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox"]
            )
            page = await browser.new_page()
            await page.set_viewport_size({"width": 1400, "height": 1800})
            await page.goto(url)
            await page.wait_for_timeout(25000)
            await page.mouse.move(500, 500)
            await page.evaluate("window.scrollBy(0, 800)")
            await page.wait_for_timeout(5000)
            await page.screenshot(path=filename, full_page=True)
            await browser.close()
            return filename
    except Exception as e:
        return None

# ===================== LIQUIDITY LOCK DETECTION =====================
def check_liquidity_lock(image_path):
    img = cv2.imread(image_path)
    if img is None:
        return "❌ Lock detection failed: image not found"

    h, w, _ = img.shape
    lock_coord = (1148, 326)
    search_radius = 15

    x1 = max(lock_coord[0] - search_radius, 0)
    y1 = max(lock_coord[1] - search_radius, 0)
    x2 = min(lock_coord[0] + search_radius, w)
    y2 = min(lock_coord[1] + search_radius, h)

    lock_area = img[y1:y2, x1:x2]
    hsv = cv2.cvtColor(lock_area, cv2.COLOR_BGR2HSV)

    lower_green = np.array([35, 40, 40])
    upper_green = np.array([95, 255, 255])
    mask = cv2.inRange(hsv, lower_green, upper_green)
    green_pixels = cv2.countNonZero(mask)

    return "🔒 Locked" if green_pixels > 5 else "❌ No Lock Found"

# ===================== SAFETY SCORE CALCULATION =====================
def calculate_safety_score(token_info, dex_info):
    score = 0
    warnings = []

    # Liquidity Lock (50%)
    if token_info:
        pass
    lock_status = "🔒 Locked"
    if lock_status == "🔒 Locked":
        score += 50
    else:
        warnings.append("Liquidity is not locked")

    # Honeypot (20%)
    if dex_info:
        if dex_info.get('honeypot'):
            warnings.append("Avoid: Token is a honeypot and not tradable")
        else:
            score += 20

    # Mint Authority Disabled (10%)
    audit = token_info.get('audit', {}) if token_info else {}
    if audit.get('mintAuthorityDisabled'):
        score += 10
    else:
        warnings.append("Mint authority still enabled")

    # Freeze Authority Disabled (10%)
    if audit.get('freezeAuthorityDisabled'):
        score += 10
    else:
        warnings.append("Freeze authority still enabled")

    # Top Holders % (5%)
    top_holders = audit.get('topHoldersPercentage')
    if top_holders is not None:
        try:
            top_holders = float(top_holders)
            if top_holders <= 20:
                score += 5
            else:
                warnings.append(f"Don't trade: Top holders own {top_holders:.2f}% of this token. They could dump anytime")
        except:
            pass

    # Snipers % (extra warning)
    snipers = audit.get('snipersHoldingPercentage')
    if snipers is not None:
        try:
            snipers = float(snipers)
            if snipers > 20:
                warnings.append(f"Be careful: Snipers/bots own {snipers:.2f}% of this token. They could dump anytime")
        except:
            pass

    return score, warnings

# ===================== MAIN FUNCTION ===============================
async def main():
    token_mint = input("Enter Solana token mint address: ").strip()

    chart_task = asyncio.create_task(capture_chart(token_mint, "chart.png"))
    jupiter_task = asyncio.to_thread(fetch_jupiter_token_info, token_mint)
    dexscreener_task = asyncio.to_thread(fetch_dex_info, token_mint)

    screenshot_path = await chart_task
    token_info = await jupiter_task
    dex_info = await dexscreener_task

    lock_status = check_liquidity_lock(screenshot_path) if screenshot_path else "❌ Screenshot failed"

    output_lines = []

    if token_info:
        token_name_display = token_info.get('name') or "UNKNOWN TOKEN"
        output_lines.append(f"\n💎 Token Name: {token_name_display}")

        output_lines.append(f"🔤 Symbol: {token_info.get('symbol')}")
        output_lines.append(f"🆔 Mint Address: {token_mint}")
        output_lines.append(f"🔢 Decimals: {token_info.get('decimals')}")
        output_lines.append(f"🖼 Icon: {token_info.get('icon')}")
        output_lines.append(f"🐦 Twitter/X: {token_info.get('twitter')}")
        output_lines.append(f"👨‍💻 Developer: {token_info.get('dev')}")
        output_lines.append(f"💻 Token Program: {token_info.get('tokenProgram')}")
        output_lines.append(f"🚀 Launchpad: {token_info.get('launchpad')}")
        output_lines.append(f"📌 DEXTools: https://www.dextools.io/app/solana/pair-explorer/{token_mint}")
        output_lines.append(f"📌 Dexscreener: https://dexscreener.com/solana/{token_mint}")
        first_pool = token_info.get('firstPool', {})
        output_lines.append(f"🏊 First Pool ID: {first_pool.get('id')}")
        output_lines.append(f"🗓 First Pool Created At: {first_pool.get('createdAt')}")
        output_lines.append(f"🎓 Graduated Pool ID: {token_info.get('graduatedPool')}")
        output_lines.append(f"🗓 Graduated At: {token_info.get('graduatedAt')}")
        output_lines.append(f"💰 Circulating Supply: {format_number(token_info.get('circSupply'))}")
        output_lines.append(f"📦 Total Supply: {format_number(token_info.get('totalSupply'))}")
        output_lines.append(f"💎 FDV: {format_number(token_info.get('fdv'))}")
        output_lines.append(f"📊 Market Cap: {format_number(token_info.get('mcap'))}")
        output_lines.append(f"💵 Price (USD): ${format_number(token_info.get('usdPrice'))}")
        output_lines.append(f"💧 Liquidity: {format_number(token_info.get('liquidity'))}")
        output_lines.append(f"👥 Holder Count: {token_info.get('holderCount')}")
        output_lines.append(f"🌱 Organic Score: {token_info.get('organicScore')} ({token_info.get('organicScoreLabel')})")
        output_lines.append(f"🏷 Tags: {', '.join(token_info.get('tags', []))}")
        output_lines.append(f"🔗 Bonding Curve: {token_info.get('bondingCurve')}")
        output_lines.append(f"🕒 Updated At: {token_info.get('updatedAt')}")
        audit = token_info.get('audit', {})
        output_lines.append(f"\n🛡 --- AUDIT INFO --- 🛡")
        output_lines.append(f"• MintAuthorityDisabled: {audit.get('mintAuthorityDisabled')}")
        output_lines.append(f"• FreezeAuthorityDisabled: {audit.get('freezeAuthorityDisabled')}")
        output_lines.append(f"• TopHoldersPercentage: {audit.get('topHoldersPercentage')}")
        output_lines.append(f"• SnipersHoldingPercentage: {audit.get('snipersHoldingPercentage')}")
        output_lines.append(f"• DevMigrations: {audit.get('devMigrations')}")

    if dex_info:
        output_lines.append(f"\n💎 --- DEXSCREENER INFO --- 💎")
        output_lines.append(f"🆔 Pair Address: {dex_info['pair_address']}")
        output_lines.append(f"⏳ Pair Created At: {dex_info['pair_created_at']}")
        output_lines.append(f"🕒 Token Age: {dex_info['token_age']}")
        output_lines.append(f"🖼 Quote Token Logo: {dex_info['quote_token_logo']}")

        output_lines.append("\n📈 --- PRICE CHANGE ---")
        price_change = dex_info.get('price_change', {})
        for interval in ["h24","h6","h1"]:
            change = price_change.get(interval)
            emoji = "🟢" if change and float(change) > 0 else "🔴" if change and float(change) < 0 else "⚪"
            output_lines.append(f"{interval}: {emoji} {format_number(change)}%")

        output_lines.append("\n🔄 --- TRANSACTIONS ---")
        for interval in ["h24","h6","h1"]:
            buys = dex_info['transactions'].get(interval, {}).get('buys', 0)
            sells = dex_info['transactions'].get(interval, {}).get('sells', 0)
            output_lines.append(f"{interval} → 🟢 Buys: {buys} | 🔴 Sells: {sells}")

        output_lines.append("\n💹 --- VOLUME ---")
        for interval in ["h24","h6","h1"]:
            vol_data = dex_info['volume'].get(interval, 0)
            buys = dex_info['transactions'].get(interval, {}).get('buys', 0)
            sells = dex_info['transactions'].get(interval, {}).get('sells', 0)
            if isinstance(vol_data, dict):
                buy_vol = vol_data.get('buys', 0)
                sell_vol = vol_data.get('sells', 0)
                total_vol = buy_vol + sell_vol
            else:
                total_vol = vol_data
                total_tx = buys + sells
                if total_tx > 0:
                    buy_vol = total_vol * (buys / total_tx)
                    sell_vol = total_vol * (sells / total_tx)
                else:
                    buy_vol = sell_vol = 0
            output_lines.append(
                f"{interval} → 📈 Buy Vol: {format_number(buy_vol)} | 📉 Sell Vol: {format_number(sell_vol)} | 💰 Total Vol: {format_number(total_vol)}"
            )

        output_lines.append("\n🏴 --- HONEYPOT ANALYSIS ---")
        output_lines.append("Possible honeypot ⚠️" if dex_info['honeypot'] else "Not honeypot ✅")

        output_lines.append("\n✅ --- SWAP ANALYSIS ---")
        output_lines.append("Swap issue ⚠️" if not dex_info['swap_ok'] else "Swap ok ✅")

        output_lines.append("\n📊 --- LIQUIDITY VS MARKET CAP ---")
        output_lines.append(f"Liquidity vs Market Cap: {dex_info['liq_vs_marketcap_percent']:.2f}%")
        output_lines.append("Safe ✅" if dex_info['liq_vs_marketcap_percent'] >= 10 else "TRAP ⚠️")

    output_lines.append(f"\n🛡 --- LIQUIDITY LOCK ANALYSIS ---")
    output_lines.append(f"Liquidity Lock Status: {lock_status}")

    # ================= SAFETY SCORE SECTION ==================
    safety_score, safety_warnings = calculate_safety_score(token_info, dex_info)
    output_lines.append(f"\n🛡 --- SAFETY SCORE --- 🛡")
    output_lines.append(f"Safety Score: {safety_score}/100")

    if safety_warnings:
        if safety_score >= 70:
            output_lines.append("⚠️ Score is good, but:")
        else:
            output_lines.append("⚠️ Warnings:")
        for w in safety_warnings:
            output_lines.append(f"- {w}")

    print("\n".join(output_lines))

if __name__ == "__main__":
    import nest_asyncio
    nest_asyncio.apply()
    await main()
