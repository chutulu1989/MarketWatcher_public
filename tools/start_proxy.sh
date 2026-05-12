#!/usr/bin/env bash
# Start mitmproxy with the MarketWatcher capture addon.
# Run from inside Kali WSL2:
#   bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/start_proxy.sh
#
# Windows browser proxy: 127.0.0.1:8080
# After capture press q, then run:
#   python tools/flow_to_fetcher.py

TOOLS="/mnt/c/Users/chutu/VbCode/MarketWatcher/tools"
SESSION_DIR="$TOOLS/captured_sessions"
mkdir -p "$SESSION_DIR"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
FLOW_FILE="$SESSION_DIR/${TIMESTAMP}.mitm"

echo "[*] mitmproxy starting on port 8080"
echo "[*] Flow file: $FLOW_FILE"
echo "[*] Set your browser proxy to: 127.0.0.1:8080"
echo "[*] CA cert (for HTTPS): ~/.mitmproxy/mitmproxy-ca-cert.cer"
echo "[*]   Install in Windows: certmgr.msc > Trusted Root CAs > Import"
echo ""

mitmproxy \
    --listen-port 8080 \
    --save-stream-file "$FLOW_FILE" \
    --scripts "$TOOLS/mitm_capture.py" \
    --set block_global=false
