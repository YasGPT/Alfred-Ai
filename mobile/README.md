# Alfred Android app

React Native CLI (no Expo) + TypeScript. Dark navy / violet chat UI,
push-to-talk voice (en-IN / ta-IN / hi-IN), Android TTS replies.

## Requirements

- Node >= 22, JDK 17, Android SDK (`%LOCALAPPDATA%\Android\Sdk`)
- Backend running on the laptop (see `../backend/README.md`)

## Backend connection

The app talks to `http://<laptop-LAN-IP>:8000` by default
(`src/storage.ts` → `DEFAULT_BASE_URL`, currently `192.168.0.114`).
Change it in the app: ⚙ → Backend URL. Phone and laptop must be on the
same Wi-Fi.

Debug builds allow cleartext HTTP (set by the RN gradle plugin for the
`debug` build type only); release builds keep `usesCleartextTraffic=false`.

## Run on device

```powershell
cd mobile
npx react-native run-android        # builds + installs debug APK, starts Metro
```

Or build the APK directly:

```powershell
cd mobile\android
.\gradlew assembleDebug
# -> android\app\build\outputs\apk\debug\app-debug.apk
```

Install: copy `app-debug.apk` to the phone and tap it (allow
"install unknown apps"), or `adb install app-debug.apk`.

## Voice

- Tap 🎤 → Android `SpeechRecognizer` (locale follows the language setting).
- Recognised text is auto-sent; partial text shows live above the input.
- Alfred's replies are spoken via Android TTS; tap 🎤 or "Stop" to interrupt.
- Language (English/Tamil/Hindi) is in ⚙ settings — affects STT locale, the
  `language` field sent to the backend, and TTS voice selection.
- Device note: Tamil/Hindi STT and TTS quality depends on the phone's
  installed speech services (Google app). Some devices lack Tamil voices.

## Tests

```powershell
npx tsc --noEmit
npx jest
```
