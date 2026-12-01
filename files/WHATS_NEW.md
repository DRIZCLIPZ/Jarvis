- Fixed: "Failed to remove temporary directory" warning when Jarvis closes. Apps that Jarvis opened (Discord, Spotify,
  Ollama...) were borrowing files from Jarvis's temporary folder and keeping them locked. Now they start fully separate
- Jarvis also deletes old leftover temporary folders from before (each one was about 200 MB)
