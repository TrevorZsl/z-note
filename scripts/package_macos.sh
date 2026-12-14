#!/bin/bash
# 生成 dist/z-note.app 和 dist/z-note-macos-<架构>.zip。未签名，也没有公证，仅供内部验证。
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(python -c "from version import APP_VERSION; print(APP_VERSION)")
# 只带图标：附带的微软字体不进 macOS 包。
python -m PyInstaller --noconfirm --clean --windowed --name z-note --specpath build --paths "$PWD" \
  --osx-bundle-identifier com.znote.app --icon "$PWD/assets/icons/app.ico" \
  --add-data "$PWD/assets/icons:assets/icons" --exclude-module tkinter scripts/qt_entry.py
plist=dist/z-note.app/Contents/Info.plist
plutil -replace LSUIElement -bool true "$plist"     # 只在菜单栏显示，不占 Dock
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
codesign --force --deep --sign - dist/z-note.app    # 改过 Info.plist 后要重新做本机签名
ditto -c -k --keepParent dist/z-note.app "dist/z-note-macos-$(uname -m).zip"
