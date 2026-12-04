<div align="center">

<img src="docs/media/hero.png" alt="The Dark Moon inside a Carian sigil, star trails wheeling around it, and AGE OF STARS beneath" width="100%">

# Age of Stars · terminal

*An Elden Ring terminal for kitty: an intro that conjures Ranni's Dark Moon out of starlight,
then a Caria greeting and a moonlit prompt.*

![kitty](https://img.shields.io/badge/kitty-0.48+-c9ad72?style=flat-square&labelColor=07080b)
![zsh](https://img.shields.io/badge/shell-zsh-c9ad72?style=flat-square&labelColor=07080b)
![fastfetch](https://img.shields.io/badge/fastfetch-c9ad72?style=flat-square&labelColor=07080b)
![starship](https://img.shields.io/badge/starship-c9ad72?style=flat-square&labelColor=07080b)
![Drawn in Python](https://img.shields.io/badge/drawn%20in-Python%20·%20numpy%20·%20cairo-8fb4ff?style=flat-square&labelColor=07080b)

</div>

---

Open a kitty window and the night begins. The stars kindle, a great star falls, a Carian sigil
writes itself, and the Dark Moon is conjured in its heart. Then the terminal settles into the
greeting: the Caria crest, and your system described in the game's own words.

## The intro: *Moonrise*

<div align="center">
<img src="docs/media/intro.webp" alt="The Moonrise intro: stars kindle, a star falls, the heavens turn, a sigil writes itself and the Dark Moon is conjured in its heart" width="100%">
<br>
<sub><i>Rendered offline at 30 fps. In kitty it runs at 60. Press any key to skip it.</i></sub>
</div>

<br>

It plays in the first kitty window after you log in, or whenever you run `moonrise`. It tells
Ranni's ending in about eleven seconds:

| Time | What you see | Why |
|---:|---|---|
| **0.0&nbsp;s** | Darkness. Stars kindle one by one in a warped-noise nebula. | Night falls on the Lands Between. |
| **0.9&nbsp;s** | Faint lines join some stars into constellations. | The *stars of fate* that Radahn holds in place. |
| **2.6&nbsp;s** | A great star falls along a long curved arc. | Radahn falls, and the stars are free. |
| **3.3&nbsp;s** | The whole sky begins to turn, leaving long-exposure trails. | *"The stars move once more."* |
| **3.6&nbsp;s** | A Carian sigil writes itself stroke by stroke: ring, inscription, two hexagrams, crescents. | Carian sorcery draws its power from the stars. |
| **5.5&nbsp;s** | Starlight spirals down into the heart of the sigil. | The Dark Moon isn't seen rising: it is *conjured*. |
| **6.8&nbsp;s** | The light condenses into one cold point, then a shockwave. | The moment of birth. The sigil eases to a stop and holds still. |
| **7.0&nbsp;s** | The moon swells out of the point, and a gold ring closes around it. | As the Dark Moon swells in Ranni's hand before she looses it. |
| **8.7&nbsp;s** | **AGE OF STARS** in carved capitals; *the stars move once more*. | The ending's name. |
| **10.6&nbsp;s** | It fades, and your shell is back. | |

<details>
<summary><b>Six moments, side by side</b></summary>
<br>
<img src="docs/media/intro-beats.png" alt="Six labelled frames of the intro">
</details>

<details>
<summary><b>How it runs inside a terminal</b></summary>
<br>

The intro is drawn in Python and shown through kitty's graphics protocol, at full resolution:

- **Stars are sub-pixel splats**, drawn at exact float positions every frame, so they glide instead of
  stepping from pixel to pixel. Trails are long exposures, each fading in its own buffer.
- **The moon, the title and the falling-star particles are kitty sprites.** Each is uploaded once and
  moved by kitty on the GPU, so growing is scaling, not redrawing, and nothing pixelates.
- **The sigil is vector-drawn with cairo.** It and the conjuring vortex render in their own processes,
  so the 60 fps loop never waits for them.
- **Every effect owns its own lifetime.** The falling star's train, the birth flash and the shockwave each
  fade away completely in their own layer, so no glow lingers after its moment.
- **Colour is filmic.** Light goes through an ACES curve and an ordered dither, so dark skies never band.

</details>

## The terminal

<div align="center">
<img src="docs/media/terminal.png" alt="kitty showing the Caria crest beside fastfetch's lore-named system details, and a moonlit starship prompt" width="90%">
<br>
<sub><i>Drawn from fastfetch's and starship's real output. The name and host are stand-ins.</i></sub>
</div>

<br>

| | |
|---|---|
| **Greeting** | fastfetch with the Caria crest as a real kitty image, in parchment and gold. Every label is lore: *Realm* (OS), *Vessel* (machine), *Rune* (kernel), *Since grace* (uptime), *Throne* (window manager), *Lantern* (terminal), *Glintstone* (CPU), *Mirror* (GPU), *FP* (memory), *Runes held* (disk), *Flask* (battery). It signs off with *The stars move once more.* |
| **Prompt** | starship in moonlight blues: your name, the folder and the git branch in rounded segments, and a `❯` on its own line. |
| **kitty** | JetBrains Mono Nerd Font at 11.5, 88% opacity with background blur, generous padding, a beam cursor that leaves a short trail, and slanted powerline tabs. |

## Install

**You need:** kitty, zsh, fastfetch, starship, Python 3 with numpy, Pillow and pycairo, and
[JetBrainsMono Nerd Font](https://www.nerdfonts.com/font-downloads). On Fedora:

```sh
sudo dnf install kitty zsh fastfetch starship python3-numpy python3-pillow python3-cairo
```

Then:

```sh
git clone https://github.com/BasraAC/age-of-stars-terminal
cd age-of-stars-terminal && ./install.sh
```

The installer copies the configs into place and adds one line to your `~/.zshrc`. It also fetches
the intro's two fonts, Cinzel and Cormorant Garamond, from Google Fonts. Any file it would
replace is copied to `~/.cache/age-of-stars-backup/<time>/` first.

## Use

| | |
|---|---|
| `moonrise` | Play the intro in this window |
| `moonrise --fullscreen` | Play it in a new fullscreen window |
| any key | Skip the intro |
| `AGE_OF_STARS_INTRO=0` | Never play it on its own (put this in `~/.zshrc`, above the `source` line) |
| `AGE_OF_STARS_INTRO=all` | Play it in every new kitty window, not just the first after login |

## What's in here

```
kitty/          kitty.conf, colours and tabs
starship/       starship.toml, the prompt
fastfetch/      config.jsonc and the Caria crest
zsh/            age-of-stars.zsh: the intro (once per login), the greeting, the prompt
intro/          the Moonrise intro: its engine, the widget and the Age of Stars palette
bin/moonrise    plays the intro
install.sh      puts it all in place
```

## Uninstall

Remove the `source ~/.local/share/age-of-stars/age-of-stars.zsh` line from `~/.zshrc`, delete
`~/.local/share/age-of-stars` and `~/.local/bin/moonrise`, and copy your old configs back from
`~/.cache/age-of-stars-backup/`.

---

<div align="center">

<sub>
A fan tribute. <i>Elden Ring</i> belongs to FromSoftware and Bandai Namco; this project isn't affiliated with them.
The intro and the crest are drawn entirely in code.
Cinzel and Cormorant Garamond are under the SIL Open Font License.
</sub>

<br><br>

*The stars move once more.*

</div>
