import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const run = promisify(execFile);
const timezone = 'Asia/Seoul';
const dayFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: timezone });
const statusDateFormat = new Intl.DateTimeFormat('en-US', {
  timeZone: timezone, weekday: 'short', month: 'short', day: 'numeric'
});
const weekdays = new Intl.DateTimeFormat('ko-KR', { timeZone: timezone, weekday: 'short' });
const clock = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const forecastKinds = new Set(['office', 'scheduled', 'away', 'closed']);
const scheduleKeys = new Map([
  ['teaching', 'teaching'], ['class', 'teaching'], ['meeting', 'meeting'], ['event', 'event']
]);
const poster = fileURLToPath(new URL('./e1002_photo_poster.py', import.meta.url));

function dateTime(day) {
  return Date.parse(day + 'T00:00:00+09:00');
}

function labelDate(day) {
  const month = Number(day.slice(5, 7));
  const date = Number(day.slice(8, 10));
  return `${month}월 ${date}일 (${weekdays.format(dateTime(day))})`;
}

async function fetchBytes(url, maxBytes, redirect = 'follow') {
  const response = await fetch(url, {
    cache: 'no-store', redirect, signal: AbortSignal.timeout(10000)
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const pieces = [];
  let length = 0;
  for await (const piece of response.body) {
    length += piece.length;
    if (length > maxBytes) throw new Error('Response exceeds allowed size');
    pieces.push(piece);
  }
  return Buffer.concat(pieces);
}

async function fetchJson(url, maxBytes = 256 * 1024) {
  return JSON.parse(await fetchBytes(url, maxBytes));
}

async function currentStatus(day) {
  const source = new URL(
    process.env.E1002_PAGE || 'https://chungmaruq.github.io/sensecraft/office-hours-live.html'
  );
  const status = await fetchJson(new URL('status.json', source));
  if (!status || status.date !== statusDateFormat.format(dateTime(day)) ||
      !status.headline || status.source !== 'calendar') {
    throw new Error('Calendar feed is not for the rendered Seoul date');
  }
  return status;
}

async function datedForecast(day, mode) {
  const path = process.env.E1002_TOMORROW_FILE;
  const url = process.env.E1002_TOMORROW_URL;
  if (!path && !url) return null;
  const forecast = path ? JSON.parse(await readFile(path, 'utf8')) : await fetchJson(url);
  const expected = dayFormat.format(dateTime(day) + (mode === 'evening' ? 86400000 : 0));
  if (!forecast || forecast.date !== expected) throw new Error('Tomorrow forecast is missing or stale');
  return forecast;
}

function publicState(status) {
  if (!status) return 'unknown';
  if (['weekend', 'holiday', 'closed'].includes(status.absence_reason) ||
      status.status_label === 'NO HOURS' || status.state === 'closed' ||
      status.detail === 'Holiday schedule.') return 'closed';
  if (status.status_label === 'AFTER HOURS' || status.state === 'off_hours') return 'after_hours';
  if (['offsite', 'leave', 'away'].includes(status.absence_reason) ||
      ['offsite', 'leave', 'away', 'remote'].includes(status.state)) return 'away';
  if (status.status_label === 'SCHEDULED' || status.headline === 'Limited Today') return 'scheduled';
  if (status.status_label === 'CAMPUS DAY' || status.state === 'available') return 'office';
  return 'unknown';
}

function scheduleKey(status) {
  const types = Array.isArray(status.agenda) ? status.agenda.map(item => item?.type) :
    [status.up_next_1_type, status.up_next_2_type].filter(Boolean);
  const keys = new Set(types.map(type => scheduleKeys.get(type) || 'scheduled'));
  if (keys.size === 1) return [...keys][0];
  if (!keys.size) return scheduleKeys.get(status.dot_hint) || 'scheduled';
  return 'scheduled';
}

function restrictedWindow(status) {
  const guidance = status?.dot_guidance;
  if (guidance?.kind === 'morning') return '오전에';
  if (guidance && ['from', 'before'].includes(guidance.kind) && clock.test(guidance.time)) {
    return `${guidance.time}${guidance.kind === 'from' ? ' 이후' : ' 이전'}`;
  }
  if (clock.test(status?.visit_after)) return `${status.visit_after} 이후`;
  if (clock.test(status?.visit_before)) return `${status.visit_before} 이전`;
  return '';
}

function posterCopy(state, status, day, forecast) {
  if (state === 'office') return {
    scene: 'office', title: ['Office', 'Hours'], notice: ['방문 시간에는', '가볍게 노크해 주세요.']
  };
  if (state === 'scheduled') {
    const scene = scheduleKey(status);
    const window = restrictedWindow(status);
    const generic = {
      teaching: '수업이 끝나는 시간을', meeting: '회의가 끝나는 시간을',
      event: '행사가 끝나는 시간을', scheduled: '오늘 방문 가능 시간을'
    };
    return {
      scene, title: ['Limited', 'Today'],
      notice: window ? [`오늘 ${window}`, '방문해 주세요.'] : [generic[scene], '확인해 주세요.']
    };
  }
  if (state === 'unknown') return {
    scene: 'unknown', title: ['Check', 'Schedule'], notice: ['방문 전 일정을', '확인해 주세요.']
  };

  const title = ['Out of', 'Office'];
  let scene = state;
  let notice;
  if (state === 'closed') {
    const weekend = [0, 6].includes(new Date(day + 'T00:00:00Z').getUTCDay());
    notice = ['오늘은 쉽니다.', weekend ? '평일에 다시 방문해 주세요.' : '방문 시간을 확인해 주세요.'];
  } else if (state === 'away') {
    scene = 'offsite';
    notice = status?.absence_reason === 'offsite'
      ? ['오늘은 외부 일정으로', '자리를 비웁니다.']
      : ['오늘은 자리를 비웁니다.', '방문 전에 확인해 주세요.'];
  } else {
    notice = ['지금은 자리를 비웠습니다.', '다음 방문 시간을 확인해 주세요.'];
  }
  let outlook;
  if (forecast?.kind === 'office') outlook = '내일은 정규 방문 시간에 방문 가능';
  if (forecast?.kind === 'scheduled') {
    const window = restrictedWindow(forecast);
    outlook = window ? `내일 ${window} 방문 가능` : '내일 방문 전 일정을 확인해 주세요.';
  }
  if (['away', 'closed'].includes(forecast?.kind)) outlook = '내일은 방문이 어렵습니다.';
  return { scene, title, notice, outlook };
}

function seasonFor(day) {
  return ['winter', 'spring', 'summer', 'autumn'][Math.floor(Number(day.slice(5, 7)) % 12 / 3)];
}

async function checkedArt(day, slot, state) {
  const base = new URL(process.env.E1002_PHOTO_ART_BASE_URL ||
    'https://raw.githubusercontent.com/ChungmaruQ/ChungmaruQ.github.io/e1002-photo-art/art/');
  const stem = `${day}-${slot}`;
  const filename = stem + '.jpg';
  const manifest = JSON.parse(await fetchBytes(new URL(stem + '.json', base), 8 * 1024, 'error'));
  if (!manifest || manifest.version !== 1 || manifest.date !== day || manifest.slot !== slot ||
      manifest.state !== state || manifest.season !== seasonFor(day) ||
      !Number.isInteger(manifest.weather_code) || manifest.file !== filename ||
      !/^[a-f0-9]{64}$/.test(manifest.sha256)) throw new Error('Photo manifest mismatch');
  const bytes = await fetchBytes(new URL(filename, base), 2 * 1024 * 1024, 'error');
  if (bytes.length < 4 || bytes.readUInt16BE(0) !== 0xffd8 ||
      bytes.readUInt16BE(bytes.length - 2) !== 0xffd9 ||
      createHash('sha256').update(bytes).digest('hex') !== manifest.sha256) {
    throw new Error('Photo verification failed');
  }
  return bytes;
}

async function render(day, slot, state, card, output) {
  const defaults = fileURLToPath(new URL(`./e1002-photo-defaults/${card.scene}.jpg`, import.meta.url));
  await mkdir(dirname(output), { recursive: true });
  const work = await mkdtemp(join(dirname(output), '.e1002-photo-'));
  try {
    const path = join(work, 'render.png');
    const args = ['--date', labelDate(day), '--image-date', day, '--title', ...card.title, '--notice', ...card.notice];
    if (card.outlook) args.push('--outlook', card.outlook);
    const renderPhoto = photo => run(process.env.E1002_PYTHON || '/usr/bin/python3',
      [poster, photo, path, ...args], { timeout: 60000 });
    try {
      const photo = join(work, 'verified.jpg');
      await writeFile(photo, await checkedArt(day, slot, state));
      await renderPhoto(photo);
    } catch {
      console.warn(`No usable generated photo for ${day} ${slot} ${state}; using the ${card.scene} default`);
      await renderPhoto(defaults);
    }
    const png = await readFile(path);
    if (png.length < 45 || png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
        png.subarray(12, 16).toString('ascii') !== 'IHDR' ||
        png.readUInt32BE(16) !== 800 || png.readUInt32BE(20) !== 480 ||
        png.subarray(-12).toString('hex') !== '0000000049454e44ae426082') {
      throw new Error('Renderer did not produce a complete 800×480 PNG');
    }
    await rename(path, output);
  } finally {
    await rm(work, { recursive: true, force: true });
  }
}

const [mode, output] = process.argv.slice(2);
if (!['morning', 'evening', 'forecast-morning'].includes(mode) || !output) {
  throw new Error('Usage: node deploy/render-e1002.mjs morning|evening|forecast-morning output.png');
}
const today = dayFormat.format(new Date());
const evening = mode === 'evening';
const slot = evening ? 'evening' : 'morning';
const suffix = evening ? '-evening' : '';
const imageDay = output.match(new RegExp(`(?:^|/)(\\d{4}-\\d{2}-\\d{2})${suffix}\\.png$`))?.[1];
if (!imageDay && (mode === 'forecast-morning' || (evening && process.env.E1002_TOMORROW_FILE))) {
  throw new Error('Expected a dated image filename');
}
const day = imageDay || today;
if (!Number.isFinite(dateTime(day)) || dayFormat.format(dateTime(day)) !== day) {
  throw new Error('Invalid render date');
}
if (mode === 'morning' && day !== today) throw new Error('Morning image must be dated today');

let forecast;
let current;
if (mode !== 'morning') forecast = await datedForecast(day, mode);
if (mode === 'forecast-morning' && (!forecast || !forecastKinds.has(forecast.kind))) {
  throw new Error('No reliable morning forecast');
}
if (evening) {
  current = await currentStatus(day).catch(() => null);
} else if (day === today) {
  current = await currentStatus(day);
} else {
  current = forecast;
}
const currentState = mode === 'forecast-morning' && day !== today ? forecast.kind : publicState(current);
const state = evening && !['away', 'closed'].includes(currentState) ? 'after_hours' : currentState;
await render(day, slot, state, posterCopy(state, current, day, evening ? forecast : null), output);
