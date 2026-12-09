/**
 * Backend URL bundled into the standalone Android APK.
 *
 * When deploying `backend/` to a cloud host (Render, Railway, Koyeb, etc.),
 * update `DEFAULT_BACKEND_URL` to your `https://...` URL and run
 * `gradlew assembleRelease` so anyone you send the APK to works over 4G/5G
 * with zero setup or laptop connection.
 */
export const DEFAULT_BACKEND_URL = 'http://192.168.1.8:8000';

/**
 * Legacy LAN URLs from earlier dev builds that may still reside in AsyncStorage
 * (`alfred.baseUrl`) from auto-saving Settings and would otherwise override
 * `DEFAULT_BACKEND_URL`.
 */
export const STALE_DEFAULT_BACKEND_URLS: ReadonlySet<string> = new Set([
  'http://192.168.0.114:8000',
]);
