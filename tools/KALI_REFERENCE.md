# MarketWatcher — Kali WSL2 Reference

## Access the Kali distro

```powershell
# From Windows PowerShell / CMD
wsl -d kali-linux

# Run a single command without entering the shell
wsl -d kali-linux -- bash -c "<command>"

# Mount point: Windows C:\ is at /mnt/c inside Kali
# Project root inside Kali: /mnt/c/Users/chutu/VbCode/MarketWatcher
```

## Startup (run this at the start of every Kali session)

```bash
# From inside Kali
bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/kali_env.sh

# From Windows PowerShell
wsl -d kali-linux -- bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/kali_env.sh
```

The startup script:
- Starts Tor and confirms the circuit is live
- Checks all Python deps (stem, feedparser, PySocks, requests)
- Checks all tool binaries (mitmproxy, proxychains4, whatweb, wafw00f, ffuf)
- Prints the quick-command reference

---

## Credentials

| Item     | Value           |
|----------|-----------------|
| Distro   | kali-linux      |
| User     | claude          |
| Password | claude          |
| sudo     | passwordless (check /etc/sudoers.d/) |

---

## Tor

```bash
sudo service tor start          # start
sudo service tor status         # check
sudo service tor restart        # new circuit (slow — use NEWNYM instead)

# Renew circuit without restarting
echo -e 'AUTHENTICATE ""\r\nSIGNAL NEWNYM\r\nQUIT' | nc 127.0.0.1 9051

# Verify circuit is active
curl --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip

# torrc location
sudo nano /etc/tor/torrc
# Key settings:
#   SocksPort 9050
#   ControlPort 9051
#   HashedControlPassword <hash>   # if you want password auth on control port
```

## proxychains

```bash
# Config: /etc/proxychains4.conf
# Make sure last line is: socks5 127.0.0.1 9050

proxychains4 python3 market_dashboard.py    # route scraper through Tor
proxychains4 curl https://example.com       # test any command
```

---

## mitmproxy (API discovery)

```bash
# Start capture session (intercept financial APIs)
bash /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/start_proxy.sh

# Then in Windows: set browser proxy to 127.0.0.1:8080
# Browse to the target financial site
# Press q to stop capture, results saved to tools/captured_sessions/

# Convert captured flows to Python fetcher stubs
python3 /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/flow_to_fetcher.py

# CA cert for HTTPS interception (install in Windows after first mitmproxy run):
# File: ~/.mitmproxy/mitmproxy-ca-cert.cer
# Windows: certmgr.msc → Trusted Root Certification Authorities → Import
```

---

## Diagnostic tools

```bash
# Diagnose why a scraper is getting blocked
python3 /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/diagnose_scraper.py \
    --url https://markets.newyorkfed.org

# Fuzz for undocumented API endpoints
python3 /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/fuzz_endpoints.py \
    --base https://markets.newyorkfed.org/api \
    --wordlist /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/wordlists/api_paths.txt \
    --threads 4

# Full scraper health report (checks all METRIC_META sources)
python3 /mnt/c/Users/chutu/VbCode/MarketWatcher/tools/scraper_health.py
```

---

## Run MarketWatcher with Tor

```powershell
# From Windows PowerShell (Tor must be running in Kali first)
# Set USE_TOR=1 in .env, then:
cd C:\Users\chutu\VbCode\MarketWatcher
python market_dashboard.py

# Or run directly in Kali:
wsl -d kali-linux -- bash -c "cd /mnt/c/Users/chutu/VbCode/MarketWatcher && USE_TOR=1 python3 market_dashboard.py"
```

---

## Install / update tools

```bash
sudo apt-get update && sudo apt-get install -y \
    tor proxychains4 mitmproxy whatweb wafw00f ffuf \
    python3-stem python3-pip metagoofil recon-ng spiderfoot

pip3 install stem feedparser "requests[socks]" PySocks
```

---

## WSL2 networking notes

- Kali's `localhost` is NOT the same as Windows `localhost` in WSL2
- To reach Kali's Tor SOCKS5 from Windows Python: use the WSL2 IP, not 127.0.0.1
  ```python
  import subprocess
  wsl_ip = subprocess.check_output(
      ["wsl", "-d", "kali-linux", "--", "hostname", "-I"]
  ).decode().split()[0]
  # use f"socks5h://{wsl_ip}:9050" as proxy
  ```
- The `fetchers.py` Tor implementation handles this automatically via `USE_TOR=1`
