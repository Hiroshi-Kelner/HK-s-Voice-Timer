# HK's Voice Timer

HK's Voice Timer is a Windows desktop countdown timer controlled by spoken
durations. It runs quietly in the system tray, records from a Windows
microphone, and uses Whisper base.en through faster-whisper to recognize speech
locally.

## Features

- Start timers with a tray action or the default global shortcut, **Shift+F1**.
- Recognize hours, minutes, and seconds using natural spoken phrases.
- View the app status, microphone state, and latest transcript.
- Use a custom alarm sound or the built-in repeating beep.
- Receive Windows notifications when a timer finishes.
- Test microphone transcription without opening a timer.
- Change the global shortcut and alarm sound from the settings window.
- Add or remove an automatic Windows Startup launch.
- Keep microphone processing local by using the downloaded speech model.

## Requirements

- Windows 10 or Windows 11
- Python 3.10 or newer
- A working microphone with Windows microphone access enabled
- Internet access only if the speech model needs to be downloaded

The app uses PySide6 for its desktop interface and `sounddevice` for microphone
capture. Install the Python dependencies with:

```powershell
python -m pip install -r requirements.txt
```

## Speech model

The app downloads `Systran/faster-whisper-base.en` into:

```text
faster-whisper-base.en\
```

The model recognizes English speech, uses CPU int8 inference and voice activity
detection, and stays loaded in the main process while the app runs. On startup,
the app displays a loading status and then minimizes to the system tray.

If the model directory or model weights are missing, open the app settings (right click on system tray icon) and use the setup tool. The app downloads the model into the application folder. 

## Using the app

1. Open **HK's Voice Timer** from the system tray. Click once to start listening directly. Right click and click on "Open Settings" to open settings
2. Speak a duration clearly within the three-second listening window.
3. When the duration is recognized, a countdown window opens.
4. Close the countdown window to stop its alarm.

Example phrases include:
- Full command ; "Start a 25 minute timer"
- Or just the time ; "12 minutes"

If no supported duration is found, the app displays
`Could not understand a duration. Try again.` It also keeps the recognized text
in **LAST TRANSCRIPT** for troubleshooting.

## Settings

Open the app from the tray menu (right click) and then adjust these options:

### Global shortcut

The default shortcut is `Shift+F1`. Use **Capture** to press a new
combination, or enter a keyboard combination in the text field, then select
**Save**.

The shortcut must be a valid combination supported by the `keyboard` package.
If Windows or another app has reserved a combination, choose another one.

### Timer voice confirmation

Use **Speak with timer confirmation** to toggle spoken timer confirmations.
Adjust **Speech speed** from 50% to 200%; 100% uses the speech engine's default
rate. Both settings are saved in `settings.json`.

### Alarm sound

Choose **Alarm sound -> Choose** to select a local audio file. The app will
loop it after the timer reaches zero. Select **Default** to restore the
built-in repeating beep.

The custom sound path is saved in `settings.json`. If the file is moved or
deleted, the app reports the problem and falls back to the default beep.

### Test listen

**Test listen** records and transcribes speech for the same three-second
window, but it does not start a timer. Use this to check microphone access,
speech recognition, and spoken-duration parsing.

## Start with Windows

Run `add_to_startup.bat` to create an **HK's Voice Timer** shortcut in your
current user's Startup folder.

The script prefers a packaged executable at:

```text
dist\HK's Voice Timer.exe
```

Otherwise, it uses `.venv\Scripts\pythonw.exe` and falls back to `pythonw.exe`
from `PATH`.

Run `remove_from_startup.bat` to remove the Startup shortcut. These scripts do
not remove the project files or application settings.

## Configuration and files

| Path | Purpose |
| --- | --- |
| `main.pyw` | Main application entry point |
| `settings.json` | Saved shortcut, alarm sound, recording duration, and timer speech settings |
| `icon.ico` | Application and tray icon |
| `GoogleSans-VariableFont_GRAD,opsz,wght.ttf` | Interface font |
| `faster-whisper-base.en\` | Downloaded local speech model |
| `add_to_startup.bat` | Add the app to Windows Startup |
| `remove_from_startup.bat` | Remove the app from Windows Startup |

Keep `settings.json` writable. The app updates its shortcut, alarm, recording
duration, and timer speech settings inside this file.

## Troubleshooting

### The app says the voice model is missing

Open the app and select **SETUP -> Voice model -> Install**. If downloading
fails, verify internet access and rerun the installer from the app. The model
directory must contain `config.json` and `model.bin`.

### No speech is recognized

- Confirm that the correct microphone is selected as the Windows default input.
- Allow microphone access for desktop apps in Windows Privacy settings.
- Reduce nearby noise and speak within the three-second recording window.
- Use **Test listen** and compare the **LAST TRANSCRIPT** text.

### The timer is not created

Speak an explicit supported unit such as "minutes," "seconds," or "hours."
The test listener can confirm whether transcription recognized a duration.

### The shortcut does not work

Open the app settings, capture a different shortcut, and select **Save**. If
an unsupported hotkey is entered, the app reports `Shortcut unavailable`.

### Notifications or the alarm do not appear

Check Windows notification permissions. Timer windows remain open when timers
finish and continue looping the alarm until the window is closed.

## Privacy

Speech is recorded and transcribed locally with Whisper base.en. The app does
not require a cloud speech API. The duration phrase is only held in the app's
current transcript display; the app settings store only the hotkey and alarm
sound path.
