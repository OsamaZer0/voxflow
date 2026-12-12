-- VoxFlow Hyprland / Omarchy Keybindings
-- Add to ~/.config/hypr/bindings.lua

o.bind("F9", "Live Transcribe Toggle", "$HOME/.local/bin/dictation-ctl live-toggle")
o.bind("SHIFT + F9", "VoxFlow Retry Last Recording", "$HOME/.local/bin/dictation-ctl retry")
o.bind("ALT + SHIFT + C", "Command Mode (Edit Selection by Voice)", "$HOME/.local/bin/dictation-ctl command-toggle")
o.rebind("ALT + SPACE", "Toggle dictation", "$HOME/.local/bin/dictation-ctl voxtype toggle")
hl.unbind("ALT + Alt_R")
o.bind_hold(
  "ALT + Alt_R",
  "Start dictation (push-to-talk)",
  "$HOME/.local/bin/dictation-ctl voxtype start",
  "Stop dictation (push-to-talk)",
  "$HOME/.local/bin/dictation-ctl voxtype stop",
  { ignore_mods = true }
)
