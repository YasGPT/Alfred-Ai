import {executeAlfredAction, formatActionSummary} from '../src/actions';

describe('Android action allowlist safety', () => {
  test('blocks unallowlisted apps', async () => {
    const res = await executeAlfredAction({
      type: 'open_app',
      app: 'com.evil.arbitrary',
    });
    expect(res.ok).toBe(false);
    expect(res.status).toBe('rejected');
  });

  test('blocks javascript: or non-http links', async () => {
    const res = await executeAlfredAction({
      type: 'open_url',
      url: 'javascript:alert(1)',
    });
    expect(res.ok).toBe(false);
    expect(res.status).toBe('invalid_url');
  });

  test('formats music, timer, and reminder summaries cleanly', () => {
    expect(
      formatActionSummary({
        type: 'play_music',
        app: 'spotify',
        song: 'Perfect',
        artist: 'Ed Sheeran',
      }),
    ).toBe('Open Spotify: "Perfect" by Ed Sheeran');
    expect(
      formatActionSummary({
        type: 'set_timer',
        duration_seconds: 300,
        label: 'Tea',
      }),
    ).toBe('Set timer (300s): Tea');
    expect(
      formatActionSummary({
        type: 'set_reminder',
        title: 'Study Java',
        time_24h: '20:00',
      }),
    ).toBe('Set reminder "Study Java" at 20:00');
  });

  test('rejects invalid timer duration and unavailable native timer/reminder handlers honestly', async () => {
    const badTimer = await executeAlfredAction({
      type: 'set_timer',
      duration_seconds: 0,
    });
    expect(badTimer.ok).toBe(false);
    expect(badTimer.status).toBe('invalid_duration');

    const unsupportedTimer = await executeAlfredAction({
      type: 'set_timer',
      duration_seconds: 120,
      label: 'Break',
    });
    expect(unsupportedTimer.ok).toBe(false);
    expect(unsupportedTimer.status).toBe('unsupported');

    const unsupportedReminder = await executeAlfredAction({
      type: 'set_reminder',
      title: 'Study Java',
      time_24h: '20:00',
    });
    expect(unsupportedReminder.ok).toBe(false);
    expect(unsupportedReminder.status).toBe('unsupported');
  });
});
