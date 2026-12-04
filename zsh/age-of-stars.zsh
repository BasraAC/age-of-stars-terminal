# Age of Stars terminal: sourced from ~/.zshrc (install.sh adds the line).
#
# In a new kitty window: the Moonrise intro (once per login), then the Caria greeting.
#   AGE_OF_STARS_INTRO=0     in ~/.zshrc, before the source line: never play the intro
#   AGE_OF_STARS_INTRO=all   play it in every new kitty window
if [[ -o interactive && "$TERM" == xterm-kitty && -z "$AGE_OF_STARS_GREETED" && $SHLVL -le 1 ]]; then
  export AGE_OF_STARS_GREETED=1
  _aos_mark="${XDG_RUNTIME_DIR:-/tmp}/age-of-stars-intro-played"
  case "${AGE_OF_STARS_INTRO:-once}" in
    0|off|no) ;;
    all) "$HOME/.local/bin/moonrise" ;;
    *) if [[ ! -e "$_aos_mark" ]]; then
         : > "$_aos_mark"
         "$HOME/.local/bin/moonrise"
       fi ;;
  esac
  unset _aos_mark
  command -v fastfetch >/dev/null && fastfetch
fi
command -v starship >/dev/null && eval "$(starship init zsh)"
