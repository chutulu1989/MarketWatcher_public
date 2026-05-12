#!/usr/bin/env bash
# =============================================================================
# MarketWatcher — Kali WSL2 environment startup
# Run from inside Kali: bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/kali_env.sh
# Or from Windows:      wsl -d kali-linux -- bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/kali_env.sh
# =============================================================================

set -e

MW_ROOT="/mnt/c/Users/chutu/VbCode/MarketWatcher"
TOOLS="$MW_ROOT/tools"

echo "[*] MarketWatcher Kali environment"
echo "[*] MW_ROOT : $MW_ROOT"
echo "[*] Kali    : $(cat /etc/os-release | grep PRETTY_NAME | cut -d= -f2)"
echo ""

# ── 1. Start Tor if not running ───────────────────────────────────────────────
if ! pgrep -x tor > /dev/null; then
    echo "[+] Starting Tor..."
    sudo service tor start
    sleep 3
fi
TOR_OK=$(curl -s --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip 2>/dev/null | grep -c '"IsTor":true' || true)
if [ "$TOR_OK" -eq 1 ]; then
    echo "[+] Tor SOCKS5 proxy: 127.0.0.1:9050 — circuit active"
else
    echo "[!] Tor running but circuit not confirmed — check /var/log/tor/log"
fi

# ── 2. Python deps check ──────────────────────────────────────────────────────
echo ""
echo "[*] Python deps:"
for pkg in stem feedparser requests PySocks; do
    python3 -c "import $pkg" 2>/dev/null \
        && echo "    [+] $pkg" \
        || echo "    [!] MISSING: pip3 install $pkg"
done

# ── 3. Tool presence check ────────────────────────────────────────────────────
echo ""
echo "[*] Kali tools:"
for tool in mitmproxy proxychains4 whatweb wafw00f ffuf; do
    which "$tool" > /dev/null 2>&1 \
        && echo "    [+] $tool ($(which $tool))" \
        || echo "    [!] MISSING: sudo apt install $tool"
done

# ── 4. Quick reference ────────────────────────────────────────────────────────
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  QUICK COMMANDS"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Tor circuit renew : echo -e 'AUTHENTICATE \"\"\r\nSIGNAL NEWNYM\r\nQUIT' | nc 127.0.0.1 9051"
echo "  mitmproxy         : bash $TOOLS/start_proxy.sh"
echo "  diagnose scraper  : python3 $TOOLS/diagnose_scraper.py --url <URL>"
echo "  fuzz endpoints    : python3 $TOOLS/fuzz_endpoints.py --base <URL> --wordlist $TOOLS/wordlists/api_paths.txt"
echo "  scraper health    : python3 $TOOLS/scraper_health.py"
echo "  run with Tor      : USE_TOR=1 python3 $MW_ROOT/market_dashboard.py"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
