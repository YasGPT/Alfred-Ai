package com.alfred.app

import android.Manifest
import android.app.Activity
import android.app.SearchManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.net.Uri
import android.provider.AlarmClock
import android.provider.CalendarContract
import android.provider.ContactsContract
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.provider.Settings
import android.util.Base64
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.BaseActivityEventListener
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.util.Calendar
import kotlin.math.max
import kotlin.math.roundToInt

class AlfredActionsModule(reactContext: ReactApplicationContext) :
    ReactContextBaseJavaModule(reactContext) {

  companion object {
    private const val REQ_PICK_IMAGE = 7101
    private const val REQ_CAPTURE_PHOTO = 7102
    private const val REQ_PICK_DOCUMENT = 7103
    private const val MAX_IMAGE_DIM = 1280
    private const val MAX_PDF_BYTES = 4 * 1024 * 1024
    private const val MAX_TEXT_READ_BYTES = 120 * 1024
  }

  private val pickerLock = Any()
  @Volatile private var pendingPickerPromise: Promise? = null
  @Volatile private var pendingCameraFile: File? = null

  private val activityEventListener = object : BaseActivityEventListener() {
    override fun onActivityResult(
        activity: Activity,
        requestCode: Int,
        resultCode: Int,
        data: Intent?,
    ) {
      if (requestCode != REQ_PICK_IMAGE &&
          requestCode != REQ_CAPTURE_PHOTO &&
          requestCode != REQ_PICK_DOCUMENT) {
        return
      }
      val promise: Promise?
      val camFile: File?
      synchronized(pickerLock) {
        promise = pendingPickerPromise
        camFile = pendingCameraFile
        pendingPickerPromise = null
        pendingCameraFile = null
      }
      if (promise == null) {
        camFile?.delete()
        return
      }
      if (resultCode != Activity.RESULT_OK) {
        camFile?.delete()
        promise.resolve(null)
        return
      }
      Thread {
        try {
          when (requestCode) {
            REQ_PICK_IMAGE -> handlePickedImage(data?.data, promise)
            REQ_CAPTURE_PHOTO -> handleCapturedPhoto(camFile, data, promise)
            REQ_PICK_DOCUMENT -> handlePickedDocument(data?.data, promise)
          }
        } catch (e: Exception) {
          camFile?.delete()
          promise.reject("PICK_FAILED", e.message ?: "Failed to read attachment", e)
        }
      }.start()
    }
  }

  init {
    reactContext.addActivityEventListener(activityEventListener)
  }

  override fun getName(): String = "AlfredActions"

  private val packageMap = mapOf(
      "spotify" to "com.spotify.music",
      "youtube_music" to "com.google.android.apps.youtube.music",
      "youtube" to "com.google.android.youtube",
      "chrome" to "com.android.chrome",
      "whatsapp" to "com.whatsapp",
      "maps" to "com.google.android.apps.maps",
      "gmail" to "com.google.android.gm",
      "messages" to "com.google.android.apps.messaging",
  )

  private fun isPackageInstalled(pkg: String): Boolean {
    return try {
      reactApplicationContext.packageManager.getPackageInfo(pkg, 0)
      true
    } catch (_: Exception) {
      false
    }
  }

  private fun canResolveIntent(intent: Intent): Boolean {
    return intent.resolveActivity(reactApplicationContext.packageManager) != null
  }

  private fun buildOpenAppIntent(appId: String): Intent? {
    val pm = reactApplicationContext.packageManager
    packageMap[appId]?.let { pkg ->
      return pm.getLaunchIntentForPackage(pkg)
    }
    return when (appId) {
      "settings" -> Intent(Settings.ACTION_SETTINGS)
      "camera" -> Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA)
      "clock" -> Intent(AlarmClock.ACTION_SHOW_ALARMS)
      "calculator" -> Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, Intent.CATEGORY_APP_CALCULATOR)
      "phone" -> Intent(Intent.ACTION_DIAL)
      "messages" -> Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, Intent.CATEGORY_APP_MESSAGING)
      else -> null
    }
  }

  @ReactMethod
  fun getInstalledCapabilities(promise: Promise) {
    try {
      val list = Arguments.createArray()
      for ((appId, pkg) in packageMap) {
        if (isPackageInstalled(pkg)) {
          list.pushString(appId)
        }
      }
      for (sysId in listOf("settings", "camera", "clock", "calculator", "phone", "messages")) {
        val intent = buildOpenAppIntent(sysId)
        if (intent != null && canResolveIntent(intent)) {
          list.pushString(sysId)
        }
      }
      promise.resolve(list)
    } catch (e: Exception) {
      promise.reject("CAPABILITIES_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun openApp(appId: String, promise: Promise) {
    val result = Arguments.createMap()
    val pkg = packageMap[appId]
    if (pkg != null && !isPackageInstalled(pkg)) {
      result.putBoolean("ok", false)
      result.putString("status", "not_installed")
      result.putString("message", "$appId is not installed on this device.")
      promise.resolve(result)
      return
    }
    val intent = buildOpenAppIntent(appId)
    if (intent == null || !canResolveIntent(intent)) {
      result.putBoolean("ok", false)
      result.putString("status", "unavailable")
      result.putString("message", "Could not find a supported handler for $appId.")
      promise.resolve(result)
      return
    }
    try {
      intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      reactApplicationContext.startActivity(intent)
      result.putBoolean("ok", true)
      result.putString("status", "opened")
      result.putString("message", "Opened $appId.")
      promise.resolve(result)
    } catch (e: Exception) {
      result.putBoolean("ok", false)
      result.putString("status", "launch_failed")
      result.putString("message", "Android prevented opening $appId: ${e.message}")
      promise.resolve(result)
    }
  }

  @ReactMethod
  fun playMusic(appId: String, song: String, artist: String?, promise: Promise) {
    val result = Arguments.createMap()
    val pkg = packageMap[appId]
    if (pkg == null) {
      result.putBoolean("ok", false)
      result.putString("status", "unsupported_app")
      result.putString("message", "Unsupported music app: $appId.")
      promise.resolve(result)
      return
    }
    if (!isPackageInstalled(pkg)) {
      result.putBoolean("ok", false)
      result.putString("status", "not_installed")
      result.putString("message", "$appId is not installed on this device.")
      promise.resolve(result)
      return
    }

    val query = if (!artist.isNullOrBlank()) "$song $artist".trim() else song.trim()

    // Try standard Android media-play-from-search intent first for Spotify / YT Music
    if (appId == "spotify" || appId == "youtube_music") {
      val playIntent = Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).apply {
        setPackage(pkg)
        putExtra(MediaStore.EXTRA_MEDIA_FOCUS, MediaStore.Audio.Media.ENTRY_CONTENT_TYPE)
        putExtra(SearchManager.QUERY, query)
        putExtra(MediaStore.EXTRA_MEDIA_TITLE, song.trim())
        if (!artist.isNullOrBlank()) {
          putExtra(MediaStore.EXTRA_MEDIA_ARTIST, artist.trim())
        }
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      }
      if (canResolveIntent(playIntent)) {
        try {
          reactApplicationContext.startActivity(playIntent)
          val label = if (appId == "spotify") "Spotify" else "YouTube Music"
          result.putBoolean("ok", true)
          result.putString("status", "media_search_launched")
          result.putString(
              "message",
              "Sent playback request for \"$query\" to $label. Note: direct auto-play depends on your $label account and login state."
          )
          promise.resolve(result)
          return
        } catch (_: Exception) {
          // Fall through to app search view
        }
      }
    }

    // Search view fallback inside the specific app
    val fallbackUri = when (appId) {
      "spotify" -> Uri.parse("spotify:search:${Uri.encode(query)}")
      "youtube_music" -> Uri.parse("https://music.youtube.com/search?q=${Uri.encode(query)}")
      "youtube" -> Uri.parse("https://www.youtube.com/results?search_query=${Uri.encode(query)}")
      else -> null
    }
    if (fallbackUri != null) {
      val searchIntent = Intent(Intent.ACTION_VIEW, fallbackUri).apply {
        setPackage(pkg)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      }
      if (canResolveIntent(searchIntent)) {
        try {
          reactApplicationContext.startActivity(searchIntent)
          result.putBoolean("ok", true)
          result.putString("status", "search_opened")
          result.putString("message", "Opened search for \"$query\" — tap play to start listening.")
          promise.resolve(result)
          return
        } catch (_: Exception) {
          // Fall through to plain launch
        }
      }
    }

    // Last safe fallback: open the app main screen honestly
    val launchIntent = reactApplicationContext.packageManager.getLaunchIntentForPackage(pkg)
    if (launchIntent != null) {
      try {
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        reactApplicationContext.startActivity(launchIntent)
        result.putBoolean("ok", true)
        result.putString("status", "app_opened_only")
        result.putString("message", "Opened the app, but automatic search isn't supported here — search \"$query\" manually.")
        promise.resolve(result)
        return
      } catch (_: Exception) {
      }
    }

    result.putBoolean("ok", false)
    result.putString("status", "launch_failed")
    result.putString("message", "Failed to open $appId for \"$query\".")
    promise.resolve(result)
  }

  @ReactMethod
  fun openSettings(section: String, promise: Promise) {
    val action = when (section) {
      "wifi" -> Settings.ACTION_WIFI_SETTINGS
      "bluetooth" -> Settings.ACTION_BLUETOOTH_SETTINGS
      "sound" -> Settings.ACTION_SOUND_SETTINGS
      "display" -> Settings.ACTION_DISPLAY_SETTINGS
      "apps" -> Settings.ACTION_APPLICATION_SETTINGS
      "tts" -> "com.android.settings.TTS_SETTINGS"
      else -> Settings.ACTION_SETTINGS
    }
    val result = Arguments.createMap()
    var intent = Intent(action)
    if (!canResolveIntent(intent)) {
      intent = Intent(Settings.ACTION_SETTINGS)
    }
    try {
      intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      reactApplicationContext.startActivity(intent)
      result.putBoolean("ok", true)
      result.putString("status", "opened")
      result.putString("message", "Opened Android Settings.")
      promise.resolve(result)
    } catch (e: Exception) {
      result.putBoolean("ok", false)
      result.putString("status", "launch_failed")
      result.putString("message", "Could not open Settings: ${e.message}")
      promise.resolve(result)
    }
  }

  @ReactMethod
  fun openUrl(url: String, promise: Promise) {
    val result = Arguments.createMap()
    val parsed = try {
      Uri.parse(url.trim())
    } catch (_: Exception) {
      null
    }
    val scheme = parsed?.scheme?.lowercase()
    if (parsed == null || (scheme != "http" && scheme != "https")) {
      result.putBoolean("ok", false)
      result.putString("status", "invalid_url")
      result.putString("message", "Refused unsafe or invalid URL.")
      promise.resolve(result)
      return
    }
    try {
      val intent = Intent(Intent.ACTION_VIEW, parsed).apply {
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      }
      reactApplicationContext.startActivity(intent)
      result.putBoolean("ok", true)
      result.putString("status", "opened")
      result.putString("message", "Opened link in browser.")
      promise.resolve(result)
    } catch (e: Exception) {
      result.putBoolean("ok", false)
      result.putString("status", "launch_failed")
      result.putString("message", "Could not open link: ${e.message}")
      promise.resolve(result)
    }
  }

  @ReactMethod
  fun resolveContacts(query: String, promise: Promise) {
    val granted = ContextCompat.checkSelfPermission(
        reactApplicationContext,
        Manifest.permission.READ_CONTACTS
    ) == PackageManager.PERMISSION_GRANTED
    if (!granted) {
      promise.reject("PERMISSION_DENIED", "Contacts permission not granted")
      return
    }
    val q = query.trim().lowercase()
    val matches = Arguments.createArray()
    if (q.isEmpty()) {
      promise.resolve(matches)
      return
    }
    try {
      val cr = reactApplicationContext.contentResolver
      val cursor = cr.query(
          ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
          arrayOf(
              ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
              ContactsContract.CommonDataKinds.Phone.NUMBER
          ),
          null,
          null,
          ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC"
      )
      cursor?.use { c ->
        val nameIdx = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME)
        val numIdx = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.NUMBER)
        val seen = HashSet<String>()
        while (c.moveToNext() && seen.size < 5) {
          val name = if (nameIdx >= 0) c.getString(nameIdx) else null
          val num = if (numIdx >= 0) c.getString(numIdx) else null
          if (!name.isNullOrBlank() && !num.isNullOrBlank()) {
            if (name.lowercase().contains(q)) {
              val key = "${name.lowercase()}|$num"
              if (seen.add(key)) {
                val item = Arguments.createMap()
                item.putString("name", name)
                item.putString("number", num)
                matches.pushMap(item)
              }
            }
          }
        }
      }
      promise.resolve(matches)
    } catch (e: Exception) {
      promise.reject("CONTACTS_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun dialNumber(phoneNumber: String, promise: Promise) {
    val result = Arguments.createMap()
    val sanitized = phoneNumber.replace(Regex("[^0-9+*#-]"), "")
    if (sanitized.isEmpty()) {
      result.putBoolean("ok", false)
      result.putString("status", "invalid_number")
      result.putString("message", "No valid phone number to dial.")
      promise.resolve(result)
      return
    }
    try {
      val intent = Intent(Intent.ACTION_DIAL, Uri.parse("tel:$sanitized")).apply {
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      }
      reactApplicationContext.startActivity(intent)
      result.putBoolean("ok", true)
      result.putString("status", "dialer_opened")
      result.putString("message", "Opened dialer with $sanitized — tap call to connect.")
      promise.resolve(result)
    } catch (e: Exception) {
      result.putBoolean("ok", false)
      result.putString("status", "launch_failed")
      result.putString("message", "Could not open phone dialer: ${e.message}")
      promise.resolve(result)
    }
  }

  @ReactMethod
  fun setTimer(durationSeconds: Int, label: String?, promise: Promise) {
    val result = Arguments.createMap()
    val secs = durationSeconds.coerceIn(1, 86400)
    val cleanLabel = label?.trim()?.take(80)
    val intent = Intent(AlarmClock.ACTION_SET_TIMER).apply {
      putExtra(AlarmClock.EXTRA_LENGTH, secs)
      if (!cleanLabel.isNullOrEmpty()) {
        putExtra(AlarmClock.EXTRA_MESSAGE, cleanLabel)
      }
      putExtra(AlarmClock.EXTRA_SKIP_UI, false)
      addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
    if (!canResolveIntent(intent)) {
      result.putBoolean("ok", false)
      result.putString("status", "unavailable")
      result.putString("message", "No Android Clock/Timer app found to handle timer requests.")
      promise.resolve(result)
      return
    }
    try {
      reactApplicationContext.startActivity(intent)
      val mins = secs / 60
      val rem = secs % 60
      val durText = if (mins > 0 && rem == 0) "${mins}m" else if (mins > 0) "${mins}m ${rem}s" else "${secs}s"
      result.putBoolean("ok", true)
      result.putString("status", "timer_opened")
      result.putString("message", "Opened Clock timer for $durText${if (!cleanLabel.isNullOrEmpty()) " ($cleanLabel)" else ""}.")
      promise.resolve(result)
    } catch (e: Exception) {
      result.putBoolean("ok", false)
      result.putString("status", "launch_failed")
      result.putString("message", "Could not start timer: ${e.message}")
      promise.resolve(result)
    }
  }

  @ReactMethod
  fun setReminder(title: String, time24h: String, dateIso: String?, promise: Promise) {
    val result = Arguments.createMap()
    val cleanTitle = title.trim().take(120)
    if (cleanTitle.isEmpty()) {
      result.putBoolean("ok", false)
      result.putString("status", "invalid_title")
      result.putString("message", "Reminder title is required.")
      promise.resolve(result)
      return
    }
    val parts = time24h.trim().split(":")
    val hour = parts.getOrNull(0)?.toIntOrNull()
    val minute = parts.getOrNull(1)?.toIntOrNull()
    if (hour == null || minute == null || hour !in 0..23 || minute !in 0..59) {
      result.putBoolean("ok", false)
      result.putString("status", "invalid_time")
      result.putString("message", "Invalid reminder time: $time24h.")
      promise.resolve(result)
      return
    }

    val cal = Calendar.getInstance()
    if (!dateIso.isNullOrBlank()) {
      val dParts = dateIso.trim().split("-")
      val y = dParts.getOrNull(0)?.toIntOrNull()
      val m = dParts.getOrNull(1)?.toIntOrNull()
      val d = dParts.getOrNull(2)?.toIntOrNull()
      if (y != null && m != null && d != null && m in 1..12 && d in 1..31) {
        cal.set(Calendar.YEAR, y)
        cal.set(Calendar.MONTH, m - 1)
        cal.set(Calendar.DAY_OF_MONTH, d)
      }
    }
    cal.set(Calendar.HOUR_OF_DAY, hour)
    cal.set(Calendar.MINUTE, minute)
    cal.set(Calendar.SECOND, 0)
    if (dateIso.isNullOrBlank() && cal.timeInMillis < System.currentTimeMillis()) {
      cal.add(Calendar.DAY_OF_MONTH, 1)
    }

    val calIntent = Intent(Intent.ACTION_INSERT).apply {
      data = CalendarContract.Events.CONTENT_URI
      putExtra(CalendarContract.Events.TITLE, cleanTitle)
      putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, cal.timeInMillis)
      putExtra(CalendarContract.EXTRA_EVENT_END_TIME, cal.timeInMillis + 30 * 60 * 1000L)
      addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
    if (canResolveIntent(calIntent)) {
      try {
        reactApplicationContext.startActivity(calIntent)
        result.putBoolean("ok", true)
        result.putString("status", "reminder_opened")
        result.putString("message", "Opened Calendar to save reminder \"$cleanTitle\" at $time24h.")
        promise.resolve(result)
        return
      } catch (_: Exception) {
        // Fall through to Clock alarm fallback when date is omitted
      }
    }

    if (dateIso.isNullOrBlank()) {
      val alarmIntent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
        putExtra(AlarmClock.EXTRA_HOUR, hour)
        putExtra(AlarmClock.EXTRA_MINUTES, minute)
        putExtra(AlarmClock.EXTRA_MESSAGE, cleanTitle)
        putExtra(AlarmClock.EXTRA_SKIP_UI, false)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      }
      if (canResolveIntent(alarmIntent)) {
        try {
          reactApplicationContext.startActivity(alarmIntent)
          result.putBoolean("ok", true)
          result.putString("status", "alarm_opened")
          result.putString("message", "Opened Clock alarm for \"$cleanTitle\" at $time24h — tap save to confirm.")
          promise.resolve(result)
          return
        } catch (_: Exception) {
        }
      }
    }

    result.putBoolean("ok", false)
    result.putString("status", "unavailable")
    result.putString("message", "No supported Calendar or Clock reminder handler found on this device.")
    promise.resolve(result)
  }

  @ReactMethod
  fun copyToClipboard(text: String, promise: Promise) {
    try {
      val cm = reactApplicationContext.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
      cm.setPrimaryClip(ClipData.newPlainText("Alfred", text))
      promise.resolve(true)
    } catch (e: Exception) {
      promise.reject("CLIPBOARD_ERROR", e.message, e)
    }
  }

  private val audioLock = Any()
  private var activePlayer: MediaPlayer? = null
  private var activeAudioFile: File? = null
  private var activePlaybackPromise: Promise? = null

  private fun stopAndCleanupPlayer(stoppedByUser: Boolean, errorMessage: String? = null) {
    val player: MediaPlayer?
    val audioFile: File?
    val pendingPromise: Promise?
    synchronized(audioLock) {
      player = activePlayer
      audioFile = activeAudioFile
      pendingPromise = activePlaybackPromise
      activePlayer = null
      activeAudioFile = null
      activePlaybackPromise = null
    }
    try {
      player?.setOnCompletionListener(null)
      player?.setOnPreparedListener(null)
      player?.setOnErrorListener(null)
      if (player != null) {
        try {
          if (player.isPlaying) {
            player.stop()
          }
        } catch (_: Exception) {
        }
        player.release()
      }
    } catch (_: Exception) {
    }
    try {
      audioFile?.delete()
    } catch (_: Exception) {
    }
    if (pendingPromise != null) {
      if (errorMessage != null) {
        pendingPromise.reject("AUDIO_PLAY_ERROR", errorMessage)
      } else {
        pendingPromise.resolve(!stoppedByUser)
      }
    }
  }

  @ReactMethod
  fun playAudioBase64(base64Audio: String, promise: Promise) {
    stopAndCleanupPlayer(stoppedByUser = true)
    try {
      val bytes = Base64.decode(base64Audio, Base64.DEFAULT)
      if (bytes.isEmpty()) {
        promise.reject("AUDIO_EMPTY", "Decoded audio buffer was empty")
        return
      }
      val tempFile = File.createTempFile("alfred_tts_", ".mp3", reactApplicationContext.cacheDir)
      FileOutputStream(tempFile).use { fos -> fos.write(bytes) }

      val mp = MediaPlayer()
      mp.setAudioAttributes(
          AudioAttributes.Builder()
              .setUsage(AudioAttributes.USAGE_MEDIA)
              .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
              .build())
      mp.setDataSource(tempFile.absolutePath)

      synchronized(audioLock) {
        activePlayer = mp
        activeAudioFile = tempFile
        activePlaybackPromise = promise
      }

      mp.setOnCompletionListener { completedPlayer ->
        val matches = synchronized(audioLock) { activePlayer === completedPlayer }
        if (matches) {
          stopAndCleanupPlayer(stoppedByUser = false)
        }
      }
      mp.setOnErrorListener { errorPlayer, what, extra ->
        val matches = synchronized(audioLock) { activePlayer === errorPlayer }
        if (matches) {
          stopAndCleanupPlayer(stoppedByUser = true, errorMessage = "MediaPlayer error ($what, $extra)")
        }
        true
      }
      mp.setOnPreparedListener { preparedPlayer ->
        val stillActive = synchronized(audioLock) { activePlayer === preparedPlayer }
        if (stillActive) {
          try {
            preparedPlayer.start()
          } catch (e: Exception) {
            stopAndCleanupPlayer(stoppedByUser = true, errorMessage = e.message ?: "Failed to start audio")
          }
        }
      }
      mp.prepareAsync()
    } catch (e: Exception) {
      stopAndCleanupPlayer(stoppedByUser = true)
      promise.reject("AUDIO_INIT_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun stopAudioPlayback(promise: Promise) {
    stopAndCleanupPlayer(stoppedByUser = true)
    promise.resolve(true)
  }

  @ReactMethod
  fun quitToHome(promise: Promise) {
    stopAndCleanupPlayer(stoppedByUser = true)
    val activity = reactApplicationContext.currentActivity
    if (activity == null) {
      promise.resolve(false)
      return
    }
    activity.runOnUiThread {
      try {
        activity.moveTaskToBack(true)
        promise.resolve(true)
      } catch (_: Exception) {
        promise.resolve(false)
      }
    }
  }

  private fun queryDisplayName(uri: Uri, fallback: String): String {
    try {
      reactApplicationContext.contentResolver.query(
          uri,
          arrayOf(OpenableColumns.DISPLAY_NAME),
          null,
          null,
          null,
      )?.use { cursor ->
        if (cursor.moveToFirst()) {
          val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
          if (idx >= 0) {
            val name = cursor.getString(idx)
            if (!name.isNullOrBlank()) return name
          }
        }
      }
    } catch (_: Exception) {
    }
    return fallback
  }

  private fun compressBitmapToMap(bitmap: Bitmap, name: String): com.facebook.react.bridge.WritableMap {
    val w = bitmap.width.coerceAtLeast(1)
    val h = bitmap.height.coerceAtLeast(1)
    val maxDim = max(w, h)
    val scaled = if (maxDim > MAX_IMAGE_DIM) {
      val ratio = MAX_IMAGE_DIM.toFloat() / maxDim.toFloat()
      val nw = (w * ratio).roundToInt().coerceAtLeast(1)
      val nh = (h * ratio).roundToInt().coerceAtLeast(1)
      Bitmap.createScaledBitmap(bitmap, nw, nh, true)
    } else {
      bitmap
    }
    val baos = ByteArrayOutputStream()
    scaled.compress(Bitmap.CompressFormat.JPEG, 82, baos)
    if (scaled !== bitmap) {
      scaled.recycle()
    }
    val bytes = baos.toByteArray()
    return Arguments.createMap().apply {
      putString("kind", "image")
      putString("name", name)
      putString("mimeType", "image/jpeg")
      putString("dataBase64", Base64.encodeToString(bytes, Base64.NO_WRAP))
      putInt("sizeBytes", bytes.size)
    }
  }

  private fun decodeDownsampledUri(uri: Uri): Bitmap? {
    val cr = reactApplicationContext.contentResolver
    val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    cr.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, opts) }
    var sample = 1
    val maxDim = max(opts.outWidth, opts.outHeight)
    if (maxDim > MAX_IMAGE_DIM) {
      var half = maxDim
      while (half / 2 >= MAX_IMAGE_DIM) {
        sample *= 2
        half /= 2
      }
    }
    val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
    return cr.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, decodeOpts) }
  }

  private fun handlePickedImage(uri: Uri?, promise: Promise) {
    if (uri == null) {
      promise.resolve(null)
      return
    }
    val bmp = decodeDownsampledUri(uri)
    if (bmp == null) {
      promise.reject("IMAGE_DECODE", "Could not decode selected image.")
      return
    }
    val name = queryDisplayName(uri, "photo.jpg")
    val map = compressBitmapToMap(bmp, name)
    bmp.recycle()
    promise.resolve(map)
  }

  private fun handleCapturedPhoto(camFile: File?, data: Intent?, promise: Promise) {
    try {
      if (camFile != null && camFile.exists() && camFile.length() > 0) {
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(camFile.absolutePath, opts)
        var sample = 1
        var half = max(opts.outWidth, opts.outHeight)
        while (half / 2 >= MAX_IMAGE_DIM) {
          sample *= 2
          half /= 2
        }
        val bmp = BitmapFactory.decodeFile(
            camFile.absolutePath,
            BitmapFactory.Options().apply { inSampleSize = sample },
        )
        if (bmp != null) {
          val map = compressBitmapToMap(bmp, "camera_photo.jpg")
          bmp.recycle()
          promise.resolve(map)
          return
        }
      }
      @Suppress("DEPRECATION")
      val thumb = data?.extras?.get("data") as? Bitmap
      if (thumb != null) {
        val map = compressBitmapToMap(thumb, "camera_photo.jpg")
        promise.resolve(map)
        return
      }
      promise.resolve(null)
    } finally {
      camFile?.delete()
    }
  }

  private fun handlePickedDocument(uri: Uri?, promise: Promise) {
    if (uri == null) {
      promise.resolve(null)
      return
    }
    val cr = reactApplicationContext.contentResolver
    val name = queryDisplayName(uri, "document.txt")
    val mime = (cr.getType(uri) ?: "").lowercase()
    val isPdf = mime == "application/pdf" || name.lowercase().endsWith(".pdf")

    if (isPdf) {
      val bytes = cr.openInputStream(uri)?.use { stream ->
        val buffer = ByteArrayOutputStream()
        val chunk = ByteArray(16384)
        var total = 0
        while (true) {
          val n = stream.read(chunk)
          if (n <= 0) break
          total += n
          if (total > MAX_PDF_BYTES) {
            promise.reject("PICK_TOO_LARGE", "PDF must be smaller than 4 MB.")
            return
          }
          buffer.write(chunk, 0, n)
        }
        buffer.toByteArray()
      }
      if (bytes == null || bytes.isEmpty()) {
        promise.reject("PICK_EMPTY", "Selected PDF could not be read.")
        return
      }
      val map = Arguments.createMap().apply {
        putString("kind", "document")
        putString("name", name)
        putString("mimeType", "application/pdf")
        putString("dataBase64", Base64.encodeToString(bytes, Base64.NO_WRAP))
        putInt("sizeBytes", bytes.size)
      }
      promise.resolve(map)
      return
    }

    val ext = name.substringAfterLast('.', "").lowercase()
    val allowedTextExts = setOf(
        "txt", "md", "markdown", "csv", "tsv", "json", "xml", "html", "htm",
        "py", "js", "jsx", "ts", "tsx", "kt", "java", "c", "cpp", "h",
        "sql", "sh", "yaml", "yml", "ini", "cfg", "log", "css",
    )
    val looksText = mime.startsWith("text/") ||
        mime == "application/json" ||
        mime == "application/xml" ||
        ext in allowedTextExts
    if (!looksText) {
      promise.reject(
          "PICK_UNSUPPORTED",
          "Supported documents: PDF (<=4 MB), TXT, MD, CSV, JSON, and code files.",
      )
      return
    }

    val rawBytes = cr.openInputStream(uri)?.use { stream ->
      val out = ByteArrayOutputStream()
      val buf = ByteArray(8192)
      var total = 0
      while (total < MAX_TEXT_READ_BYTES) {
        val n = stream.read(buf, 0, minOf(buf.size, MAX_TEXT_READ_BYTES - total))
        if (n <= 0) break
        out.write(buf, 0, n)
        total += n
      }
      out.toByteArray()
    } ?: ByteArray(0)

    val textContent = String(rawBytes, Charsets.UTF_8).trim().take(60000)
    if (textContent.isEmpty()) {
      promise.reject("PICK_EMPTY", "Selected file has no readable text.")
      return
    }
    val map = Arguments.createMap().apply {
      putString("kind", "document")
      putString("name", name)
      putString("mimeType", if (mime.isNotBlank()) mime else "text/plain")
      putString("textContent", textContent)
      putInt("sizeBytes", rawBytes.size)
    }
    promise.resolve(map)
  }

  @ReactMethod
  fun pickImage(promise: Promise) {
    val activity = reactApplicationContext.currentActivity
    if (activity == null) {
      promise.reject("NO_ACTIVITY", "App window unavailable.")
      return
    }
    synchronized(pickerLock) {
      if (pendingPickerPromise != null) {
        promise.reject("PICKER_BUSY", "Another file picker is already open.")
        return
      }
      pendingPickerPromise = promise
    }
    try {
      val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
        addCategory(Intent.CATEGORY_OPENABLE)
        type = "image/*"
      }
      activity.startActivityForResult(intent, REQ_PICK_IMAGE)
    } catch (e: Exception) {
      synchronized(pickerLock) { pendingPickerPromise = null }
      promise.reject("PICKER_LAUNCH_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun capturePhoto(promise: Promise) {
    val activity = reactApplicationContext.currentActivity
    if (activity == null) {
      promise.reject("NO_ACTIVITY", "App window unavailable.")
      return
    }
    synchronized(pickerLock) {
      if (pendingPickerPromise != null) {
        promise.reject("PICKER_BUSY", "Another picker is already open.")
        return
      }
      pendingPickerPromise = promise
    }
    try {
      val tempPhoto = File.createTempFile("alfred_cam_", ".jpg", reactApplicationContext.cacheDir)
      pendingCameraFile = tempPhoto
      val photoUri = FileProvider.getUriForFile(
          reactApplicationContext,
          "${reactApplicationContext.packageName}.fileprovider",
          tempPhoto,
      )
      val intent = Intent(MediaStore.ACTION_IMAGE_CAPTURE).apply {
        putExtra(MediaStore.EXTRA_OUTPUT, photoUri)
        addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
      }
      if (!canResolveIntent(intent)) {
        tempPhoto.delete()
        synchronized(pickerLock) {
          pendingPickerPromise = null
          pendingCameraFile = null
        }
        promise.reject("CAMERA_UNAVAILABLE", "No camera app available on this device.")
        return
      }
      activity.startActivityForResult(intent, REQ_CAPTURE_PHOTO)
    } catch (e: Exception) {
      synchronized(pickerLock) {
        pendingPickerPromise = null
        pendingCameraFile?.delete()
        pendingCameraFile = null
      }
      promise.reject("CAMERA_ERROR", e.message, e)
    }
  }

  @ReactMethod
  fun pickDocument(promise: Promise) {
    val activity = reactApplicationContext.currentActivity
    if (activity == null) {
      promise.reject("NO_ACTIVITY", "App window unavailable.")
      return
    }
    synchronized(pickerLock) {
      if (pendingPickerPromise != null) {
        promise.reject("PICKER_BUSY", "Another file picker is already open.")
        return
      }
      pendingPickerPromise = promise
    }
    try {
      val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
        addCategory(Intent.CATEGORY_OPENABLE)
        type = "*/*"
        putExtra(
            Intent.EXTRA_MIME_TYPES,
            arrayOf("application/pdf", "text/*", "application/json", "application/xml"),
        )
      }
      activity.startActivityForResult(intent, REQ_PICK_DOCUMENT)
    } catch (e: Exception) {
      synchronized(pickerLock) { pendingPickerPromise = null }
      promise.reject("PICKER_LAUNCH_ERROR", e.message, e)
    }
  }

  override fun invalidate() {
    reactApplicationContext.removeActivityEventListener(activityEventListener)
    synchronized(pickerLock) {
      pendingPickerPromise = null
      pendingCameraFile?.delete()
      pendingCameraFile = null
    }
    stopAndCleanupPlayer(stoppedByUser = true)
    super.invalidate()
  }
}
