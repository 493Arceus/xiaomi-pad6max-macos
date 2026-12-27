#!/usr/bin/env bash
# Install Apple-native 5-tier 120 Hz Retina HiDPI scaling override for Xiaomi Pad 6 Max 14 (yudi)
# 14.0" 2880x1800 @ 120 Hz Dual-DSI CSOT NT36532E (DisplayVendorID=0x610, DisplayProductID=0x756e6b6e).
#
# Modeled directly on Apple's official 2880x1800 Retina MacBook Pro DisplayProductID-a00e override:
#   - 1024x640  @ 2.0x HiDPI (2048x1280 px) — Larger Text
#   - 1280x800  @ 2.0x HiDPI (2560x1600 px) — Medium-Large
#   - 1440x900  @ 2.0x HiDPI (2880x1800 px) — Default (1:1 Native Retina)
#   - 1680x1050 @ 2.0x HiDPI (3360x2100 px) — More Space
#   - 1920x1200 @ 2.0x HiDPI (3840x2400 px) — Most Space
#
# Installs into writable Data volume /Library/Displays/Contents/Resources/Overrides/ (never touches SSV).
set -euo pipefail

OVERRIDE_DIR="/Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610"
OVERRIDE_FILE="${OVERRIDE_DIR}/DisplayProductID-756e6b6e"

if [[ "${1:-}" == "--uninstall" ]]; then
  sudo rm -f "$OVERRIDE_FILE"
  echo "Removed $OVERRIDE_FILE (reboot or log out/in to restore default display modes)."
  exit 0
fi

sudo mkdir -p "$OVERRIDE_DIR"
sudo tee "$OVERRIDE_FILE" >/dev/null << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>DisplayVendorID</key>
	<integer>1552</integer>
	<key>DisplayProductID</key>
	<integer>1970170734</integer>
	<key>DisplayProductName</key>
	<string>Built-in Retina Display</string>
	<key>IOGFlags</key>
	<integer>4</integer>
	<key>scale-resolutions</key>
	<array>
		<data>AAAPAAAACWAAAAAB</data>
		<data>AAANIAAACDQAAAAB</data>
		<data>AAAKAAAABkAAAAAB</data>
		<data>AAAIAAAABQAAAAAB</data>
		<data>AAAEAAAAAwAAAAAB</data>
		<data>AAADIAAAAlgAAAAB</data>
		<data>AAACgAAAAeAAAAAB</data>
		<data>AAAKAAAABaAAAAABACAAAA==</data>
		<data>AAAHgAAABLAAAAABACAAAA==</data>
		<data>AAAHgAAABDgAAAABACAAAA==</data>
		<data>AAAFAAAAAtAAAAABACAAAA==</data>
		<data>AAAGkAAABBoAAAAB</data>
		<data>AAAFoAAAA4QAAAAB</data>
		<data>AAAFAAAAAyAAAAAB</data>
		<data>AAAPAAAACWAAAAAJAKAAAA==</data>
		<data>AAANIAAACDQAAAAJAKAAAA==</data>
		<data>AAALQAAABwgAAAAJAKAAAA==</data>
		<data>AAAKAAAABkAAAAAJAKAAAA==</data>
		<data>AAAIAAAABQAAAAAJAKAAAA==</data>
		<data>AAAHgAAABLAAAAAJAKAAAA==</data>
		<data>AAAHgAAABDgAAAAJACAAAA==</data>
		<data>AAAFAAAAAtAAAAAJACAAAA==</data>
	</array>
</dict>
</plist>
PLIST

sudo chmod 644 "$OVERRIDE_FILE"
plutil -lint "$OVERRIDE_FILE"
echo "Installed native 5-tier 120Hz Retina HiDPI override -> $OVERRIDE_FILE"
echo "Note: reboot (or restart WindowServer) for CoreDisplay to expose all 5 HiDPI scaling tiers."
