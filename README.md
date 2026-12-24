# AsciiArtChristmasTree

An animated, zero-dependency Python terminal ASCII Christmas tree builder with 24-bit TrueColor rendering.

https://github.com/user-attachments/assets/7991d40b-8079-4214-a1b0-332461e9302a

## Styles

- **`3d` (default):** Z-buffered rotating 3D volumetric multi-tiered evergreen tree with frosted snow-dusted branch tips, glowing 5-pointed golden star topper, spiraling crimson ribbon garland, twinkling lights & glass ornaments, circular icy-blue shimmering snow floor, and four wrapped 3D gift boxes orbiting the base.
- **`classic`:** Progressive flat-perspective pine tree with a shaded cedar trunk, receding horizontal snowfield horizon, glass ornaments, twinkling string lights with dynamic foliage glow, and a golden star topper.

## Requirements

- Python 3.9+ (uses only the Python standard library — no external packages required)
- A terminal with 24-bit TrueColor ANSI support (e.g., iTerm2, macOS Terminal, Kitty, Alacritty, WezTerm, Windows Terminal, GNOME Terminal)

## Usage

```bash
# Default 3D rotating Christmas tree with snow disc, ribbon garland, and presents
python3 christmas.py

# Classic horizon-plane pine tree style
python3 christmas.py --style classic

# Disable 3D rotation
python3 christmas.py --no-spin

# Bare pine tree without ornaments, lights, garland, or presents
python3 christmas.py --no-decorations

# Custom dimensions, speed, and frame rate (auto-fits terminal by default)
python3 christmas.py --width 104 --height 50 --speed 1.25 --fps 30

# Render a single static frame at timestamp T seconds
python3 christmas.py --static --time 9.0
```

## Live Keyboard Controls

| Key | Action |
|---|---|
| `m` | Switch live between `3d` and `classic` styles |
| `r` | Replay the build animation from the start |
| `p` | Toggle 3D rotation (`3d` style) |
| `g` | Toggle spiraling red ribbon garland & gift boxes (`3d` style) |
| `l` | Toggle twinkling lights & build sparkles |
| `o` | Toggle glass ornaments |
| `s` | Toggle falling snow |
| `Space` | Pause / resume animation |
| `q` / `Esc` | Quit cleanly (restores terminal screen & cursor) |
