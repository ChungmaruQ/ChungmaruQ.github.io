import { readFile } from 'node:fs/promises';

const copy = {
  offsite: ['오늘은 외부 일정으로 자리를 비웁니다.', '내일은 외부 일정으로 자리를 비웁니다.'],
  leave: ['오늘은 휴가로 자리를 비웁니다.', '내일은 휴가로 자리를 비웁니다.'],
  weekend: ['주말이라 방문 일정이 없습니다.', '내일은 주말이라 방문 일정이 없습니다.'],
  holiday: ['공휴일이라 방문 일정이 없습니다.', '내일은 공휴일이라 방문 일정이 없습니다.'],
  away: ['오늘은 자리를 비웁니다.', '내일은 자리를 비웁니다.'],
  closed: ['오늘은 방문 일정이 없습니다.', '내일은 방문 일정이 없습니다.'],
  after_hours: ['지금은 자리를 비웁니다.', '']
};

const validReason = value => typeof value === 'string' &&
  value !== 'after_hours' && Object.hasOwn(copy, value);

function isWeekend(day) {
  const weekday = new Date(day + 'T00:00:00Z').getUTCDay();
  return weekday === 0 || weekday === 6;
}

export function absenceReason(status, day) {
  if (!status) return '';
  if (validReason(status.absence_reason)) return status.absence_reason;
  if (status.detail === 'Holiday schedule.') return 'holiday';
  if (status.state === 'closed' || status.status_label === 'NO HOURS') {
    return isWeekend(day) ? 'weekend' : 'closed';
  }
  if (status.state === 'leave') return 'leave';
  if (status.state === 'offsite') return 'offsite';
  if (status.state === 'off_hours' || status.status_label === 'AFTER HOURS') return 'after_hours';
  return ['away', 'remote'].includes(status.state) ? 'away' : '';
}

const clock = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const range = /^(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d$/;
const agendaLabels = new Map([['busy', '일정'], ['meeting', '회의'], ['teaching', '수업'], ['away', '외출'], ['lunch', '점심']]);

function scheduledOutlook(forecast) {
  let guidance = '내일 방문 전 일정을 확인해 주세요.';
  if (typeof forecast.visit_after === 'string' && clock.test(forecast.visit_after)) {
    guidance = `내일 ${forecast.visit_after} 이후 방문해 주세요.`;
  } else if (typeof forecast.visit_before === 'string' && clock.test(forecast.visit_before)) {
    guidance = `내일 ${forecast.visit_before}까지 방문해 주세요.`;
  }
  const agenda = (Array.isArray(forecast.agenda) ? forecast.agenda : [])
    .filter(item => item && agendaLabels.has(item.type) && typeof item.time === 'string' && range.test(item.time))
    .slice(0, 2)
    .map(item => `${agendaLabels.get(item.type)} ${item.time.replace('-', '–')}`);
  return agenda.length ? guidance + '\n' + agenda.join(' · ') : guidance;
}

function tomorrowCopy(forecast) {
  if (!forecast) return '';
  if (forecast.kind === 'away') {
    const reason = validReason(forecast.absence_reason) ? forecast.absence_reason : 'away';
    return copy[reason][1];
  }
  if (forecast.kind === 'closed') {
    const reason = validReason(forecast.absence_reason)
      ? forecast.absence_reason : isWeekend(forecast.date) ? 'weekend' : 'closed';
    return copy[reason][1];
  }
  if (forecast.kind === 'scheduled') return scheduledOutlook(forecast);
  if (forecast.kind === 'office') return '내일은 정규 방문 시간에 방문해 주세요.';
  return '';
}

const seasons = ['winter', 'spring', 'summer', 'autumn'];
const dateFormat = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: 'long', day: 'numeric', weekday: 'long'
});

export function absencePoster(status, day, forecast, evening = false) {
  const reason = absenceReason(status, day) || (evening ? 'after_hours' : '');
  if (!reason) return null;
  const date = new Date(day + 'T00:00:00+09:00');
  const month = Number(day.slice(5, 7));
  const season = seasons[Math.floor((month % 12) / 3)];
  const parts = Object.fromEntries(dateFormat.formatToParts(date).map(({ type, value }) => [type, value]));
  return {
    name: status?.display_name || 'Prof. Hyunwoo Kim',
    date: `${parts.month} ${parts.day} ${parts.weekday}`,
    detail: copy[reason][0],
    outlook: tomorrowCopy(forecast),
    season
  };
}

export async function loadAbsencePoster(page, poster) {
  const [template, illustration, qr] = await Promise.all([
    readFile(new URL('./e1002-out-of-office.html', import.meta.url), 'utf8'),
    readFile(new URL(`./e1002-art/${poster.season}.png`, import.meta.url)),
    readFile(new URL('./e1002-art/lab-qr.png', import.meta.url))
  ]);
  await page.setContent(template);
  await page.evaluate(async ({ fields, illustration, qr }) => {
    for (const [field, value] of Object.entries(fields)) {
      document.querySelector(`[data-field="${field}"]`).textContent = value;
    }
    const images = [
      [document.querySelector('.illustration'), illustration],
      [document.querySelector('.lab-qr'), qr]
    ];
    await Promise.all(images.map(async ([img, source]) => {
      img.src = source;
      await img.decode();
    }));
    await document.fonts.ready;
  }, {
    fields: { name: poster.name, date: poster.date, detail: poster.detail, outlook: poster.outlook },
    illustration: 'data:image/png;base64,' + illustration.toString('base64'),
    qr: 'data:image/png;base64,' + qr.toString('base64')
  });
}
