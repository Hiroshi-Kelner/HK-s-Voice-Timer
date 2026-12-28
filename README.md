# HK's Voice Timer

HK's Voice Timer is a Windows countdown timer that starts from spoken durations. It runs from the system tray and uses the English Whisper `base.en` model through `faster-whisper` for local speech recognition.

## Features

- Start listening from the system tray or with the default global shortcut, **Shift+F1**.
- Recognize spoken hours, minutes, and seconds, including phrases such as “one hour and 30 minutes.”
- Configure the recording window, shortcut, and spoken timer confirmation.
- Adjust confirmation speech speed and volume, and choose a male or female system voice.
- Use a custom alarm sound or the built-in repeating beep.
- Receive a Windows notification when a timer finishes.
- Test microphone transcription without starting a timer and view the latest transcript.
- Optionally add or remove the app from Windows Startup.

## Requirements

- Windows 10 or Windows 11
- Python 3.10 or newer
- A working microphone with Windows microphone access enabled
- Internet access to download the voice model if it is not already installed

Install the Python dependencies from the project folder:

```powershell
python -m pip install -r requirements.txt
```

Run the app with:

```powershell
pythonw main.pyw
```

You can also run `python main.pyw` to see console output while troubleshooting.

## Voice model

The app uses the `Systran/faster-whisper-base.en` model. It stores the model in the project's `faster-whisper-base.en\` directory and runs inference locally on the CPU using int8. The model is loaded when the app starts.

If the model is missing or incomplete, open the settings window from the tray menu and use **SETUP → Voice model → Install**. Model installation requires an internet connection. The model directory should contain `config.json` and `model.bin`.

## Using the app

1. Start the app. It stays available in the system tray.
2. Click the tray icon or press the configured global shortcut to listen. You can also use **Listen** in the settings window.
3. Speak a duration during the recording window. The default is three seconds; change it under **Recording duration** in settings.
4. When a duration is recognized, the app opens a countdown window. If spoken confirmation is enabled, the app announces the timer using the configured system voice.
5. When the countdown ends, the app sends a Windows notification and plays the alarm. Close the countdown window to stop the alarm.

Examples:

- “Start a 25 minute timer”
- “12 minutes”
- “One hour and 30 minutes”

If no supported duration is found, the app displays `Could not understand a duration. Try again.` The recognized text is shown under **LAST TRANSCRIPT** to help troubleshoot recognition.

## Settings

Right-click the tray icon and open the settings window.

### Shortcut and recording duration

The default global shortcut is `Shift+F1`. Use **Capture** to record a new key combination, or enter one in the field and select **Save**. If the shortcut is already reserved by Windows or another app, choose a different combination.

Use **Recording duration** to set how long the app listens for each command (1–60 seconds).

### Timer voice confirmation

Use **Speak with timer confirmation** to enable or disable spoken confirmations when a timer starts. Adjust **Speech speed** and **Speech volume**, or choose the **Voice**. Available voices depend on the voices installed in Windows. These preferences are saved in `settings.json`.

### Alarm sound

Choose **Alarm sound → Choose** to select a local audio file. The selected sound loops after the timer reaches zero. Choose **Default** to restore the built-in repeating beep. If the selected file is moved or deleted, the app reports the problem and falls back to the default beep.

### Test listen

Select **Test** beside **LAST TRANSCRIPT** to record and transcribe speech for the configured recording duration without starting a timer. Use this to check microphone access, speech recognition, and duration parsing.

## Configuration and files

| Path | Purpose |
| --- | --- |
| `main.pyw` | Application entry point |
| `requirements.txt` | Python dependencies |
| `settings.json` | Saved shortcut, alarm sound, recording duration, and spoken-confirmation preferences |
| `icon.ico` | Application and tray icon |
| `GoogleSans-VariableFont_GRAD,opsz,wght.ttf` | Interface font |
| `faster-whisper-base.en\` | Downloaded local speech model |
| `add_to_startup.bat` | Add the app to Windows Startup |
| `remove_from_startup.bat` | Remove the app from Windows Startup |

Keep `settings.json` writable so the app can save preference changes.

## Troubleshooting

### The voice model is missing

Open settings and select **SETUP → Voice model → Install**. Check your internet connection if the download fails. Confirm the model directory contains `config.json` and `model.bin`.

### No speech is recognized

- Confirm the correct microphone is selected as the Windows default input.
- Allow microphone access for desktop apps in Windows Privacy settings.
- Reduce background noise and speak clearly during the recording window.
- Use **Test** and check the **LAST TRANSCRIPT** text.

### A timer is not created

Include an explicit supported unit such as “minutes,” “seconds,” or “hours.” Use **Test** to check whether the app transcribed a duration.

### The shortcut does not work

Capture or enter a different shortcut and select **Save**. Another app or Windows may have reserved the current combination.

### Notifications or the alarm do not appear

Check Windows notification permissions and audio output. The countdown window remains open when the timer finishes, and the alarm loops until you close that window.

## Privacy

Speech is transcribed locally with Whisper `base.en`; the app does not use a cloud speech-recognition API. The transcript is displayed in the app for troubleshooting. App preferences, including the shortcut, alarm path, recording duration, and spoken-confirmation settings, are stored in `settings.json`.
