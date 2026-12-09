import React from 'react';
import {Image, View} from 'react-native';
import {DARK_THEME} from '../theme';

const LOGO_ASSET = require('../assets/alfred-logo.png');
const SEND_ICON = require('../assets/ic-send.png');
const COMPOSE_ICON = require('../assets/ic-compose.png');

interface IconProps {
  size?: number;
  color?: string;
}

export function AlfredLogo({
  size = 32,
  borderColor = 'rgba(255, 255, 255, 0.16)',
}: {
  size?: number;
  active?: boolean;
  borderColor?: string;
}) {
  const radius = Math.round(size * 0.28);
  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: radius,
        overflow: 'hidden',
        borderWidth: 1,
        borderColor,
        backgroundColor: '#0A0A0A',
      }}>
      <Image
        source={LOGO_ASSET}
        style={{width: '100%', height: '100%'}}
        resizeMode="cover"
      />
    </View>
  );
}

export function MenuHamburgerIcon({
  size = 18,
  color = DARK_THEME.textPrimary,
}: IconProps) {
  const w = Math.round(size * 0.85);
  return (
    <View
      style={{
        width: size,
        height: size,
        justifyContent: 'space-evenly',
        alignItems: 'center',
        paddingVertical: 2,
      }}>
      <View style={{width: w, height: 1.7, borderRadius: 1, backgroundColor: color}} />
      <View style={{width: w, height: 1.7, borderRadius: 1, backgroundColor: color}} />
      <View style={{width: w, height: 1.7, borderRadius: 1, backgroundColor: color}} />
    </View>
  );
}

export function NewChatBubbleIcon({
  size = 18,
  color = DARK_THEME.textPrimary,
}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <Image
        source={COMPOSE_ICON}
        style={{width: size, height: size, tintColor: color}}
        resizeMode="contain"
      />
    </View>
  );
}

export function CopyIcon({
  size = 14,
  color = DARK_THEME.textSecondary,
  bgColor = DARK_THEME.bg,
}: IconProps & {bgColor?: string}) {
  const s = Math.round(size * 0.68);
  return (
    <View style={{width: size, height: size}}>
      <View
        style={{
          position: 'absolute',
          top: 1,
          right: 1,
          width: s,
          height: s,
          borderRadius: 2.5,
          borderWidth: 1.3,
          borderColor: color,
        }}
      />
      <View
        style={{
          position: 'absolute',
          bottom: 1,
          left: 1,
          width: s,
          height: s,
          borderRadius: 2.5,
          borderWidth: 1.3,
          borderColor: color,
          backgroundColor: bgColor,
        }}
      />
    </View>
  );
}

export function DocumentCardIcon({
  size = 18,
  color = DARK_THEME.textSecondary,
}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: 13,
          height: 16,
          borderRadius: 2.5,
          borderWidth: 1.4,
          borderColor: color,
          padding: 2.5,
          justifyContent: 'space-evenly',
        }}>
        <View style={{width: 6, height: 1.2, backgroundColor: color}} />
        <View style={{width: 6, height: 1.2, backgroundColor: color}} />
      </View>
    </View>
  );
}

export function BulbCardIcon({
  size = 18,
  color = DARK_THEME.textSecondary,
}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: 11,
          height: 11,
          borderRadius: 6,
          borderWidth: 1.5,
          borderColor: color,
        }}
      />
      <View
        style={{
          width: 5.5,
          height: 3.5,
          borderBottomLeftRadius: 2,
          borderBottomRightRadius: 2,
          borderWidth: 1.3,
          borderTopWidth: 0,
          borderColor: color,
          marginTop: -1,
        }}
      />
    </View>
  );
}

export function MusicNoteCardIcon({
  size = 18,
  color = DARK_THEME.textSecondary,
}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: 9,
          height: 11,
          borderLeftWidth: 1.6,
          borderTopWidth: 2,
          borderRightWidth: 1.6,
          borderColor: color,
        }}
      />
      <View style={{flexDirection: 'row', gap: 5, marginTop: -2}}>
        <View style={{width: 4, height: 4, borderRadius: 2, backgroundColor: color}} />
        <View style={{width: 4, height: 4, borderRadius: 2, backgroundColor: color}} />
      </View>
    </View>
  );
}

export function ChatCardIcon({
  size = 18,
  color = DARK_THEME.textSecondary,
}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: 15,
          height: 12,
          borderRadius: 5,
          borderBottomLeftRadius: 1,
          borderWidth: 1.4,
          borderColor: color,
        }}
      />
    </View>
  );
}

export function MicIcon({size = 20, color = DARK_THEME.textPrimary, muted = false}: IconProps & {muted?: boolean}) {
  const capW = Math.max(6, Math.round(size * 0.34));
  const capH = Math.max(9, Math.round(size * 0.48));
  const cupW = Math.round(size * 0.58);
  const cupH = Math.round(size * 0.3);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: capW,
          height: capH,
          borderRadius: capW / 2,
          backgroundColor: color,
        }}
      />
      <View
        style={{
          width: cupW,
          height: cupH,
          marginTop: -Math.round(capH * 0.35),
          borderBottomLeftRadius: cupW / 2,
          borderBottomRightRadius: cupW / 2,
          borderWidth: 1.6,
          borderTopWidth: 0,
          borderColor: color,
        }}
      />
      <View
        style={{
          width: 1.6,
          height: Math.max(3, Math.round(size * 0.15)),
          backgroundColor: color,
        }}
      />
      <View
        style={{
          width: Math.round(size * 0.36),
          height: 1.6,
          borderRadius: 1,
          backgroundColor: color,
        }}
      />
      {muted && (
        <View
          style={{
            position: 'absolute',
            width: Math.round(size * 0.9),
            height: 2,
            backgroundColor: DARK_THEME.error,
            transform: [{rotate: '-42deg'}],
            borderRadius: 1,
          }}
        />
      )}
    </View>
  );
}

export function WaveformIcon({size = 18, color = DARK_THEME.black}: IconProps) {
  const barW = Math.max(2, Math.round(size * 0.11));
  const heights = [0.38, 0.72, 0.95, 0.62, 0.38];
  return (
    <View
      style={{
        width: size,
        height: size,
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-evenly',
      }}>
      {heights.map((h, i) => (
        <View
          key={i}
          style={{
            width: barW,
            height: Math.max(4, Math.round(size * h)),
            borderRadius: barW / 2,
            backgroundColor: color,
          }}
        />
      ))}
    </View>
  );
}

export function StopSquareIcon({size = 16, color = DARK_THEME.black}: IconProps) {
  const s = Math.round(size * 0.56);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View style={{width: s, height: s, borderRadius: 2.5, backgroundColor: color}} />
    </View>
  );
}

export function SendArrowIcon({size = 18, color = DARK_THEME.black}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <Image
        source={SEND_ICON}
        style={{width: size, height: size, tintColor: color}}
        resizeMode="contain"
      />
    </View>
  );
}

export function CloseXIcon({size = 18, color = DARK_THEME.white}: IconProps) {
  const len = Math.round(size * 0.72);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          position: 'absolute',
          width: len,
          height: 2,
          borderRadius: 1,
          backgroundColor: color,
          transform: [{rotate: '45deg'}],
        }}
      />
      <View
        style={{
          position: 'absolute',
          width: len,
          height: 2,
          borderRadius: 1,
          backgroundColor: color,
          transform: [{rotate: '-45deg'}],
        }}
      />
    </View>
  );
}

export function VolumeIcon({
  size = 18,
  color = DARK_THEME.textPrimary,
  muted = false,
}: IconProps & {muted?: boolean}) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View style={{flexDirection: 'row', alignItems: 'center'}}>
        <View
          style={{
            width: 4,
            height: 6,
            backgroundColor: color,
            borderTopLeftRadius: 1,
            borderBottomLeftRadius: 1,
          }}
        />
        <View
          style={{
            width: 0,
            height: 0,
            borderTopWidth: 5,
            borderBottomWidth: 5,
            borderRightWidth: 6,
            borderTopColor: 'transparent',
            borderBottomColor: 'transparent',
            borderRightColor: color,
            marginLeft: -1,
          }}
        />
        {!muted && (
          <View
            style={{
              width: 5,
              height: 10,
              marginLeft: 2,
              borderRightWidth: 1.8,
              borderTopRightRadius: 6,
              borderBottomRightRadius: 6,
              borderColor: color,
            }}
          />
        )}
      </View>
      {muted && (
        <View
          style={{
            position: 'absolute',
            width: size * 0.85,
            height: 1.8,
            backgroundColor: color,
            transform: [{rotate: '-40deg'}],
            borderRadius: 1,
          }}
        />
      )}
    </View>
  );
}

export function PlayTriangleIcon({size = 14, color = DARK_THEME.white}: IconProps) {
  const half = Math.round(size * 0.42);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: 0,
          height: 0,
          marginLeft: 2,
          borderTopWidth: half,
          borderBottomWidth: half,
          borderLeftWidth: Math.round(half * 1.5),
          borderTopColor: 'transparent',
          borderBottomColor: 'transparent',
          borderLeftColor: color,
        }}
      />
    </View>
  );
}

export function CheckCircleIcon({size = 14, color = DARK_THEME.textPrimary}: IconProps) {
  const w = Math.round(size * 0.48);
  const h = Math.round(size * 0.26);
  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        borderWidth: 1.4,
        borderColor: color,
        alignItems: 'center',
        justifyContent: 'center',
      }}>
      <View
        style={{
          width: w,
          height: h,
          borderLeftWidth: 1.6,
          borderBottomWidth: 1.6,
          borderColor: color,
          transform: [{rotate: '-45deg'}],
          marginTop: -1,
        }}
      />
    </View>
  );
}

export function AlertCircleIcon({size = 15, color = DARK_THEME.error}: IconProps) {
  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        borderWidth: 1.4,
        borderColor: color,
        alignItems: 'center',
        justifyContent: 'center',
      }}>
      <View
        style={{
          width: 1.6,
          height: Math.round(size * 0.36),
          backgroundColor: color,
          borderRadius: 1,
          marginBottom: 1.5,
        }}
      />
      <View
        style={{
          width: 2,
          height: 2,
          borderRadius: 1,
          backgroundColor: color,
        }}
      />
    </View>
  );
}

export function PlusIcon({size = 18, color = DARK_THEME.textPrimary}: IconProps) {
  const len = Math.round(size * 0.68);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View style={{width: len, height: 1.8, borderRadius: 1, backgroundColor: color}} />
      <View
        style={{
          position: 'absolute',
          width: 1.8,
          height: len,
          borderRadius: 1,
          backgroundColor: color,
        }}
      />
    </View>
  );
}

export function RefreshIcon({size = 14, color = DARK_THEME.textSecondary}: IconProps) {
  const r = Math.round(size * 0.72);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: r,
          height: r,
          borderRadius: r / 2,
          borderWidth: 1.5,
          borderColor: color,
          borderTopColor: 'transparent',
        }}
      />
      <View
        style={{
          position: 'absolute',
          top: 1,
          right: Math.round(size * 0.14),
          width: 0,
          height: 0,
          borderLeftWidth: 3.5,
          borderBottomWidth: 3.5,
          borderLeftColor: 'transparent',
          borderBottomColor: color,
        }}
      />
    </View>
  );
}

export function ShareIcon({size = 14, color = DARK_THEME.textSecondary}: IconProps) {
  const box = Math.round(size * 0.68);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: box,
          height: Math.round(box * 0.7),
          marginTop: 3,
          borderWidth: 1.4,
          borderTopWidth: 0,
          borderBottomLeftRadius: 2,
          borderBottomRightRadius: 2,
          borderColor: color,
        }}
      />
      <View
        style={{
          position: 'absolute',
          top: 2,
          width: 1.6,
          height: Math.round(size * 0.5),
          backgroundColor: color,
        }}
      />
      <View
        style={{
          position: 'absolute',
          top: 2,
          width: 5,
          height: 5,
          borderTopWidth: 1.5,
          borderLeftWidth: 1.5,
          borderColor: color,
          transform: [{rotate: '45deg'}],
        }}
      />
    </View>
  );
}

export function GlobeIcon({size = 15, color = DARK_THEME.textSecondary}: IconProps) {
  const d = Math.round(size * 0.78);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: d,
          height: d,
          borderRadius: d / 2,
          borderWidth: 1.4,
          borderColor: color,
          alignItems: 'center',
          justifyContent: 'center',
        }}>
        <View
          style={{
            width: Math.round(d * 0.45),
            height: d,
            borderRadius: d / 2,
            borderWidth: 1.1,
            borderColor: color,
          }}
        />
        <View
          style={{
            position: 'absolute',
            width: d,
            height: 1.1,
            backgroundColor: color,
          }}
        />
      </View>
    </View>
  );
}

export function ChevronDownIcon({size = 14, color = DARK_THEME.textPrimary}: IconProps) {
  const s = Math.round(size * 0.45);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: s,
          height: s,
          borderRightWidth: 1.7,
          borderBottomWidth: 1.7,
          borderColor: color,
          transform: [{rotate: '45deg'}],
          marginTop: -2,
        }}
      />
    </View>
  );
}

export function SettingsGearIcon({size = 17, color = DARK_THEME.textPrimary}: IconProps) {
  const outer = Math.round(size * 0.72);
  const inner = Math.round(size * 0.28);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: outer,
          height: outer,
          borderRadius: outer / 2,
          borderWidth: 2,
          borderStyle: 'dashed',
          borderColor: color,
          alignItems: 'center',
          justifyContent: 'center',
        }}>
        <View
          style={{
            width: inner,
            height: inner,
            borderRadius: inner / 2,
            borderWidth: 1.5,
            borderColor: color,
          }}
        />
      </View>
    </View>
  );
}

export function ExpandIcon({size = 13, color = DARK_THEME.textSecondary}: IconProps) {
  const arm = Math.round(size * 0.36);
  return (
    <View style={{width: size, height: size}}>
      <View
        style={{
          position: 'absolute',
          top: 1,
          right: 1,
          width: arm,
          height: arm,
          borderTopWidth: 1.5,
          borderRightWidth: 1.5,
          borderColor: color,
        }}
      />
      <View
        style={{
          position: 'absolute',
          bottom: 1,
          left: 1,
          width: arm,
          height: arm,
          borderBottomWidth: 1.5,
          borderLeftWidth: 1.5,
          borderColor: color,
        }}
      />
    </View>
  );
}

export function TrashIcon({size = 14, color = DARK_THEME.textSecondary}: IconProps) {
  const w = Math.round(size * 0.62);
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View style={{width: w + 3, height: 1.5, backgroundColor: color, marginBottom: 1.5}} />
      <View
        style={{
          width: w,
          height: Math.round(size * 0.56),
          borderWidth: 1.3,
          borderTopWidth: 0,
          borderBottomLeftRadius: 2,
          borderBottomRightRadius: 2,
          borderColor: color,
        }}
      />
    </View>
  );
}

export function PinIcon({size = 14, color = DARK_THEME.textSecondary}: IconProps) {
  return (
    <View style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <View
        style={{
          width: Math.round(size * 0.46),
          height: Math.round(size * 0.46),
          borderRadius: 3,
          borderWidth: 1.4,
          borderColor: color,
        }}
      />
      <View style={{width: 1.5, height: Math.round(size * 0.3), backgroundColor: color}} />
    </View>
  );
}
