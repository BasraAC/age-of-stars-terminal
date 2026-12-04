#!/usr/bin/env bash
# Install the Age of Stars terminal: kitty, the starship prompt, the fastfetch greeting and the
# Moonrise intro. Any file it would replace is copied to ~/.cache/age-of-stars-backup/<time>/ first.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKUP="$HOME/.cache/age-of-stars-backup/$(date +%Y%m%d-%H%M%S)"
SHARE="$HOME/.local/share/age-of-stars"

put() {  # put <file in this repo> <path under $HOME>
  local dest="$HOME/$2"
  if [[ -e "$dest" ]]; then
    mkdir -p "$BACKUP/$(dirname "$2")"
    cp -a "$dest" "$BACKUP/$2"
  fi
  mkdir -p "$(dirname "$dest")"
  cp -a "$HERE/$1" "$dest"
}

missing=()
for cmd in kitty fastfetch starship python3; do
  command -v "$cmd" >/dev/null || missing+=("$cmd")
done
python3 -c "import numpy, PIL, cairo" 2>/dev/null || missing+=("python3-numpy python3-pillow python3-cairo")
if (( ${#missing[@]} )); then
  echo "missing: ${missing[*]}"
  echo "on Fedora: sudo dnf install kitty fastfetch starship python3-numpy python3-pillow python3-cairo"
  exit 1
fi

put kitty/kitty.conf                  .config/kitty/kitty.conf
put kitty/age-of-stars-colors.conf    .config/kitty/age-of-stars-colors.conf
put kitty/age-of-stars-tabs.conf      .config/kitty/age-of-stars-tabs.conf
put starship/starship.toml            .config/starship.toml
put fastfetch/config.jsonc            .config/fastfetch/config.jsonc
put fastfetch/caria-crest.png         .config/fastfetch/caria-crest.png
put bin/moonrise                      .local/bin/moonrise
put zsh/age-of-stars.zsh              .local/share/age-of-stars/age-of-stars.zsh
rm -rf "$SHARE/intro"
mkdir -p "$SHARE"
cp -a "$HERE/intro" "$SHARE/intro"

# The intro's title type: Cinzel and Cormorant Garamond (SIL Open Font License), from Google Fonts
FONTS="$HOME/.local/share/fonts/EldenStyle"
mkdir -p "$FONTS"
for f in cinzel/Cinzel cormorantgaramond/CormorantGaramond cormorantgaramond/CormorantGaramond-Italic; do
  name="$(basename "$f")[wght].ttf"
  [[ -s "$FONTS/$name" ]] || curl -fsSL -o "$FONTS/$name" "https://github.com/google/fonts/raw/main/ofl/${f}%5Bwght%5D.ttf"
done
fc-cache -f "$FONTS" >/dev/null 2>&1 || true

LINE='source ~/.local/share/age-of-stars/age-of-stars.zsh'
if ! grep -qsF "$LINE" "$HOME/.zshrc"; then
  [[ -e "$HOME/.zshrc" ]] && { mkdir -p "$BACKUP"; cp -a "$HOME/.zshrc" "$BACKUP/.zshrc"; }
  printf '\n# Age of Stars terminal: intro, greeting and prompt\n%s\n' "$LINE" >> "$HOME/.zshrc"
fi

[[ -d "$BACKUP" ]] && echo "your previous files are in $BACKUP"
echo "done. Open a new kitty window, or run: moonrise"
echo "(kitty needs JetBrainsMono Nerd Font for the prompt's icons)"
