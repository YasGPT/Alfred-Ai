import {ThemeMode} from './storage';

export interface ThemeColors {
  mode: ThemeMode;
  bg: string;
  surface: string;
  card: string;
  cardElevated: string;
  composerBg: string;
  userBubble: string;
  userBubbleText: string;
  userBubbleBorder: string;
  accent: string;
  accentText: string;
  accentSoft: string;
  border: string;
  borderStrong: string;
  textPrimary: string;
  textSecondary: string;
  textMuted: string;
  codeBg: string;
  codeText: string;
  selection: string;
  online: string;
  error: string;
  errorBg: string;
  errorBorder: string;
  dangerSolid: string;
  white: string;
  black: string;
}

export const DARK_THEME: ThemeColors = {
  mode: 'dark',
  bg: '#000000',
  surface: '#0D0D0D',
  card: '#161616',
  cardElevated: '#212121',
  composerBg: '#171717',
  userBubble: '#262626',
  userBubbleText: '#FFFFFF',
  userBubbleBorder: 'rgba(255, 255, 255, 0.10)',
  accent: '#FFFFFF',
  accentText: '#000000',
  accentSoft: 'rgba(255, 255, 255, 0.10)',
  border: 'rgba(255, 255, 255, 0.12)',
  borderStrong: 'rgba(255, 255, 255, 0.34)',
  textPrimary: '#FFFFFF',
  textSecondary: '#A3A3A3',
  textMuted: '#737373',
  codeBg: '#111111',
  codeText: '#EDEDED',
  selection: 'rgba(255, 255, 255, 0.25)',
  online: '#D4D4D4',
  error: '#FCA5A5',
  errorBg: '#1C1111',
  errorBorder: 'rgba(252, 165, 165, 0.32)',
  dangerSolid: '#DC2626',
  white: '#FFFFFF',
  black: '#000000',
};

export const LIGHT_THEME: ThemeColors = {
  mode: 'light',
  bg: '#FFFFFF',
  surface: '#F7F7F8',
  card: '#F4F4F4',
  cardElevated: '#E8E8EA',
  composerBg: '#F4F4F4',
  userBubble: '#EFEFEF',
  userBubbleText: '#0D0D0D',
  userBubbleBorder: 'rgba(0, 0, 0, 0.08)',
  accent: '#0D0D0D',
  accentText: '#FFFFFF',
  accentSoft: 'rgba(0, 0, 0, 0.08)',
  border: 'rgba(0, 0, 0, 0.10)',
  borderStrong: 'rgba(0, 0, 0, 0.32)',
  textPrimary: '#0D0D0D',
  textSecondary: '#525252',
  textMuted: '#8E8E93',
  codeBg: '#F2F2F2',
  codeText: '#171717',
  selection: 'rgba(0, 0, 0, 0.16)',
  online: '#404040',
  error: '#B91C1C',
  errorBg: '#FEF2F2',
  errorBorder: 'rgba(185, 28, 28, 0.28)',
  dangerSolid: '#DC2626',
  white: '#FFFFFF',
  black: '#000000',
};

export const COLORS = DARK_THEME;

export function getTheme(mode: ThemeMode): ThemeColors {
  return mode === 'light' ? LIGHT_THEME : DARK_THEME;
}
