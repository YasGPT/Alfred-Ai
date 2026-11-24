import speech_recognition as sr

print("Microphones Python can see:")
for index, name in enumerate(sr.Microphone.list_microphone_names()):
    print(index, name)

recognizer = sr.Recognizer()
with sr.Microphone() as source:
    print("\nCalibrating for 1 second, stay quiet...")
    recognizer.adjust_for_ambient_noise(source, duration=1)
    print("Energy threshold:", recognizer.energy_threshold)
    print("Say 'Hey Brandon' now...")
    try:
        audio = recognizer.listen(source, timeout=8, phrase_time_limit=5)
    except sr.WaitTimeoutError:
        raise SystemExit("No speech detected: mic muted, wrong device, or blocked by Windows.")

print("Audio captured, sending to Google...")
try:
    print("Heard:", recognizer.recognize_google(audio))
except sr.UnknownValueError:
    print("Audio captured but not understood.")
except sr.RequestError as error:
    print("Google STT request failed (internet?):", error)