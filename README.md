# py-desktop-tools

Three small self-contained Python desktop tools:

- `function_visualizer.py` — Tkinter + matplotlib function plotter (fast startup, CJK fonts).
- `translator_app.py` — offline Argos Translate translator with screenshot OCR auto-translation.
- `remote_desktop.py` — Flask + Socket.IO server so a phone browser can view/control the desktop.

## Dependencies

```
pip install matplotlib pillow argostranslate pytesseract flask flask-socketio mss pyautogui pyperclip
```

`remote_desktop.py` is an unauthenticated LAN control server — run it only on trusted networks.

## License

MIT
