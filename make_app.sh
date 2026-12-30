#!/bin/zsh
# Builds Baton.app next to this script. Usage: ./make_app.sh [target folder]
set -e
here="${0:A:h}"; app="${1:-$here}/Baton.app"; stage="$(mktemp -d)/Baton.app"
mkdir -p "$stage/Contents/MacOS" "$stage/Contents/Resources"
cp "$here/app.py" "$here/index.html" "$here/LICENSE" "$here/docs/Baton.icns" "$stage/Contents/Resources/"
cat > "$stage/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Baton</string>
<key>CFBundleIdentifier</key><string>io.github.lolpekterev.baton</string>
<key>CFBundleExecutable</key><string>Baton</string>
<key>CFBundleIconFile</key><string>Baton</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.2.0</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
<key>LSUIElement</key><true/>
</dict></plist>
PLIST
cat > "$stage/Contents/MacOS/Baton" <<'RUN'
#!/bin/zsh -il
# a login shell, so that agents installed through npm, nvm or Homebrew are found
resources="${0:A:h}/../Resources"
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  osascript -e 'display alert "Baton needs Python 3.10 or newer" message "Install it from python.org and open Baton again."'
  exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
exec python3 "$resources/app.py" "$@"
RUN
chmod +x "$stage/Contents/MacOS/Baton"
plutil -lint -s "$stage/Contents/Info.plist"
if [[ -e "$app" ]]; then
  [[ "$(defaults read "$app/Contents/Info" CFBundleIdentifier 2>/dev/null)" == io.github.lolpekterev.baton ]] || { echo "$app exists and is not Baton"; exit 1; }
  rm -rf "$app"
fi
mv "$stage" "$app"
echo "Built $app"
