import {Linking, NativeModules, PermissionsAndroid, Platform} from 'react-native';

export type PlayMusicAction = {
  type: 'play_music';
  app: 'spotify' | 'youtube_music' | 'youtube';
  song: string;
  artist?: string;
};

export type OpenAppAction = {
  type: 'open_app';
  app: string;
};

export type OpenSettingsAction = {
  type: 'open_settings';
  section: string;
};

export type DialPhoneAction = {
  type: 'dial_phone';
  contact_name?: string;
  phone_number?: string;
  requires_confirmation?: boolean;
};

export type OpenUrlAction = {
  type: 'open_url';
  url: string;
};

export type SetTimerAction = {
  type: 'set_timer';
  duration_seconds: number;
  label?: string;
};

export type SetReminderAction = {
  type: 'set_reminder';
  title: string;
  time_24h: string;
  date_iso?: string;
  requires_confirmation?: boolean;
};

export type AlfredAction =
  | PlayMusicAction
  | OpenAppAction
  | OpenSettingsAction
  | DialPhoneAction
  | OpenUrlAction
  | SetTimerAction
  | SetReminderAction;

export interface ActionExecutionResult {
  ok: boolean;
  status: string;
  message: string;
}

export interface ContactMatch {
  name: string;
  number: string;
}

const NativeActions = NativeModules.AlfredActions as
  | {
      getInstalledCapabilities?: () => Promise<string[]>;
      openApp?: (appId: string) => Promise<ActionExecutionResult>;
      playMusic?: (
        appId: string,
        song: string,
        artist: string | null,
      ) => Promise<ActionExecutionResult>;
      openSettings?: (section: string) => Promise<ActionExecutionResult>;
      openUrl?: (url: string) => Promise<ActionExecutionResult>;
      resolveContacts?: (query: string) => Promise<ContactMatch[]>;
      dialNumber?: (phoneNumber: string) => Promise<ActionExecutionResult>;
      setTimer?: (
        durationSeconds: number,
        label: string | null,
      ) => Promise<ActionExecutionResult>;
      setReminder?: (
        title: string,
        time24h: string,
        dateIso: string | null,
      ) => Promise<ActionExecutionResult>;
      copyToClipboard?: (text: string) => Promise<boolean>;
      playAudioBase64?: (base64Audio: string) => Promise<boolean>;
      stopAudioPlayback?: () => Promise<boolean>;
      quitToHome?: () => Promise<boolean>;
      pickImage?: () => Promise<PickedAttachment | null>;
      capturePhoto?: () => Promise<PickedAttachment | null>;
      pickDocument?: () => Promise<PickedAttachment | null>;
    }
  | undefined;

export interface PickedAttachment {
  kind: 'image' | 'document';
  name: string;
  mimeType: string;
  dataBase64?: string;
  textContent?: string;
  sizeBytes?: number;
}

export async function pickImageAttachment(): Promise<PickedAttachment | null> {
  if (Platform.OS !== 'android' || !NativeActions?.pickImage) return null;
  return NativeActions.pickImage();
}

export async function capturePhotoAttachment(): Promise<PickedAttachment | null> {
  if (Platform.OS !== 'android' || !NativeActions?.capturePhoto) return null;
  return NativeActions.capturePhoto();
}

export async function pickDocumentAttachment(): Promise<PickedAttachment | null> {
  if (Platform.OS !== 'android' || !NativeActions?.pickDocument) return null;
  return NativeActions.pickDocument();
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!NativeActions?.copyToClipboard) return false;
  try {
    return await NativeActions.copyToClipboard(text);
  } catch {
    return false;
  }
}

export async function playAudioBase64(base64Audio: string): Promise<boolean> {
  if (Platform.OS !== 'android' || !NativeActions?.playAudioBase64) return false;
  return NativeActions.playAudioBase64(base64Audio);
}

export async function stopAudioPlayback(): Promise<void> {
  if (Platform.OS !== 'android' || !NativeActions?.stopAudioPlayback) return;
  try {
    await NativeActions.stopAudioPlayback();
  } catch {
    // ignore
  }
}

export async function quitToHome(): Promise<boolean> {
  if (Platform.OS !== 'android' || !NativeActions?.quitToHome) return false;
  try {
    return await NativeActions.quitToHome();
  } catch {
    return false;
  }
}

export const ALLOWLISTED_APPS = new Set([
  'spotify',
  'youtube_music',
  'youtube',
  'chrome',
  'whatsapp',
  'settings',
  'camera',
  'clock',
  'calculator',
  'maps',
  'gmail',
  'messages',
  'phone',
]);

export async function getInstalledCapabilities(): Promise<string[]> {
  if (Platform.OS !== 'android' || !NativeActions?.getInstalledCapabilities) {
    return [];
  }
  try {
    const res = await NativeActions.getInstalledCapabilities();
    return Array.isArray(res) ? res : [];
  } catch {
    return [];
  }
}

export async function requestContactsPermission(): Promise<boolean> {
  if (Platform.OS !== 'android') return false;
  try {
    const granted = await PermissionsAndroid.request(
      PermissionsAndroid.PERMISSIONS.READ_CONTACTS,
      {
        title: 'Contacts permission',
        message:
          'Alfred only checks contacts when you ask to call someone, and opens your dialer after confirmation.',
        buttonPositive: 'Allow',
        buttonNegative: 'Deny',
      },
    );
    return granted === PermissionsAndroid.RESULTS.GRANTED;
  } catch {
    return false;
  }
}

export async function resolveContactMatches(
  contactName: string,
): Promise<{permissionDenied?: boolean; matches: ContactMatch[]}> {
  if (Platform.OS !== 'android' || !NativeActions?.resolveContacts) {
    return {matches: []};
  }
  const hasPerm = await PermissionsAndroid.check(
    PermissionsAndroid.PERMISSIONS.READ_CONTACTS,
  );
  if (!hasPerm) {
    const granted = await requestContactsPermission();
    if (!granted) {
      return {permissionDenied: true, matches: []};
    }
  }
  try {
    const matches = await NativeActions.resolveContacts(contactName);
    return {matches: Array.isArray(matches) ? matches : []};
  } catch {
    return {matches: []};
  }
}

export async function executeDialNumber(
  phoneNumber: string,
): Promise<ActionExecutionResult> {
  if (NativeActions?.dialNumber) {
    return NativeActions.dialNumber(phoneNumber);
  }
  const clean = phoneNumber.replace(/[^0-9+*#-]/g, '');
  if (!clean) {
    return {
      ok: false,
      status: 'invalid_number',
      message: 'No valid phone number provided.',
    };
  }
  await Linking.openURL(`tel:${clean}`);
  return {
    ok: true,
    status: 'dialer_opened',
    message: `Opened dialer with ${clean} — tap call to connect.`,
  };
}

export async function executeAlfredAction(
  action: AlfredAction,
): Promise<ActionExecutionResult> {
  switch (action.type) {
    case 'play_music': {
      if (!NativeActions?.playMusic) {
        return {
          ok: false,
          status: 'unsupported',
          message: 'Music actions are only available on Android devices.',
        };
      }
      return NativeActions.playMusic(
        action.app,
        action.song,
        action.artist ?? null,
      );
    }
    case 'open_app': {
      if (!ALLOWLISTED_APPS.has(action.app)) {
        return {
          ok: false,
          status: 'rejected',
          message: `Blocked unapproved app launch: ${action.app}.`,
        };
      }
      if (!NativeActions?.openApp) {
        return {
          ok: false,
          status: 'unsupported',
          message: 'App launch module unavailable.',
        };
      }
      return NativeActions.openApp(action.app);
    }
    case 'open_settings': {
      if (!NativeActions?.openSettings) {
        await Linking.openSettings();
        return {
          ok: true,
          status: 'opened',
          message: 'Opened app settings.',
        };
      }
      return NativeActions.openSettings(action.section || 'main');
    }
    case 'open_url': {
      if (
        typeof action.url !== 'string' ||
        !/^https?:\/\/\S+$/i.test(action.url.trim())
      ) {
        return {
          ok: false,
          status: 'invalid_url',
          message: 'Blocked invalid or unsafe link.',
        };
      }
      if (NativeActions?.openUrl) {
        return NativeActions.openUrl(action.url.trim());
      }
      await Linking.openURL(action.url.trim());
      return {ok: true, status: 'opened', message: 'Opened link.'};
    }
    case 'dial_phone': {
      if (action.phone_number) {
        return executeDialNumber(action.phone_number);
      }
      return {
        ok: false,
        status: 'confirmation_required',
        message: 'Confirm contact and number before opening dialer.',
      };
    }
    case 'set_timer': {
      if (typeof action.duration_seconds !== 'number' || action.duration_seconds <= 0) {
        return {
          ok: false,
          status: 'invalid_duration',
          message: 'Timer duration must be greater than zero.',
        };
      }
      if (!NativeActions?.setTimer) {
        return {
          ok: false,
          status: 'unsupported',
          message: 'Timer module is only available on Android devices.',
        };
      }
      return NativeActions.setTimer(action.duration_seconds, action.label ?? null);
    }
    case 'set_reminder': {
      if (!action.title || !action.time_24h) {
        return {
          ok: false,
          status: 'invalid_reminder',
          message: 'Reminder title and time are required.',
        };
      }
      if (!NativeActions?.setReminder) {
        return {
          ok: false,
          status: 'unsupported',
          message: 'Reminder module is only available on Android devices.',
        };
      }
      return NativeActions.setReminder(
        action.title,
        action.time_24h,
        action.date_iso ?? null,
      );
    }
    default:
      return {
        ok: false,
        status: 'rejected',
        message: 'Unsupported action type.',
      };
  }
}

export function formatActionSummary(action: AlfredAction): string {
  switch (action.type) {
    case 'play_music': {
      const label =
        action.app === 'spotify'
          ? 'Spotify'
          : action.app === 'youtube_music'
            ? 'YouTube Music'
            : 'YouTube';
      return action.artist
        ? `Open ${label}: "${action.song}" by ${action.artist}`
        : `Open ${label}: "${action.song}"`;
    }
    case 'open_app':
      return `Open ${action.app.replace('_', ' ')}`;
    case 'open_settings':
      return `Open Android Settings (${action.section || 'main'})`;
    case 'open_url':
      return `Open link: ${action.url}`;
    case 'dial_phone':
      return action.phone_number
        ? `Dial ${action.contact_name ? `${action.contact_name} (${action.phone_number})` : action.phone_number}`
        : `Look up contact "${action.contact_name ?? ''}" to dial`;
    case 'set_timer':
      return action.label
        ? `Set timer (${Math.max(1, action.duration_seconds)}s): ${action.label}`
        : `Set timer (${Math.max(1, action.duration_seconds)}s)`;
    case 'set_reminder':
      return `Set reminder "${action.title}" at ${action.time_24h}${action.date_iso ? ` on ${action.date_iso}` : ''}`;
    default:
      return 'Execute device action';
  }
}
