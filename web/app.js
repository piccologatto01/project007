'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '—').replace(/[&<>"']/g,
  ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const num = n => n == null ? '—' : n.toLocaleString('ru-RU', {maximumFractionDigits: 2});
const ms = n => n == null ? '—' : num(n) + ' мс';
const date = t => new Date(t).toLocaleString('ru-RU');
const empty = text => `<div class="empty">${esc(text)}</div>`;
const views = {
  check: ['Проверка сайта', 'Найди неработающие ссылки и узнай, как быстро отвечают страницы.'],
  history: ['История проверок', 'Открой сохранённый отчёт или сравни результаты двух запусков.'],
  monitor: ['Мониторинг', 'Следи за доступностью сайтов и изменениями времени ответа.']
};
let report, historyRows = [], watched = [], busy = false;
let generation = 0;

function wave() {
  let circles = "";
  const shape = (x, i) => 44 + (i-10)*2.5 + 17*Math.sin(x/44 + i*.13);
  for (let i=0; i<=20; i++) {
    for (let x=2; x<350; x+=7) {
      const r = (0.5 + .95*Math.sin(x/350*Math.PI));
      circles += `<circle cx="${x}" cy="${shape(x,i)}" r="${r}" opacity="${.17 + x/500}"/>`;
    }
  }
  $('wave').innerHTML = circles;
}

function error(message='') {
  $('alert').textContent = message;
  $('alert').hidden = !message;
}

async function request(path, body, method) {
  const opts = {method:method || (body ? 'POST' : 'GET')};
  if (body instanceof FormData) opts.body = body;
  else if (body) {
    opts.headers = {'Content-Type':'application/json'};
    opts.body = JSON.stringify(body);
  }
  const response = await fetch(path, opts);
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === 'string'
    ? data.detail : 'Проверь адрес и параметры запроса.');
  return data;
}

async function perform(action) {
  error();
  try { await action(); }
  catch (e) { error(e.message); }
}

function table(heads, rows, message='Нет данных') {
  if (!rows.length) return empty(message);
  const header = heads.map(h => `<th scope="col">${h}</th>`).join('');
  const labeled = rows.map(row => {
    let index = 0;
    return row.replace(/<td\b/g, () => `<td data-label="${heads[index++]}"`);
  });
  return `<div class="scroll"><table><thead><tr>${header}</tr></thead>
    <tbody>${labeled.join('')}</tbody></table></div>`;
}

function metrics(pairs) {
  return '<div class="metrics">' + pairs.map(([label,value]) =>
    `<div class="metric"><span>${label}</span><strong>${esc(value)}</strong></div>`
  ).join('') + '</div>';
}

function address(p) {
  const url = new URL(p.url);
  const title = p.title || '';
  return `<td class="url" title="${esc(p.url)}">${esc(decodePath(url.pathname)+url.search)}
    <small title="${esc(title)}">${esc(title)}</small></td>`;
}

function decodePath(path) {
  try {return decodeURI(path);} catch {return path;}
}

function networkTable(pages) {
  const head = ['Страница','DNS','TCP','TLS','TTFB','Загрузка','Протокол','Сертификат до'];
  const rows = pages.map(p => `<tr>${address(p)}
    <td>${ms(p.dns_ms)}</td><td>${ms(p.tcp_ms)}</td><td>${ms(p.tls_ms)}</td>
    <td>${ms(p.ttfb_ms)}</td><td>${ms(p.download_ms)}</td>
    <td>${esc(p.http_version)}<small>${esc(p.tls_version)}</small></td>
    <td>${p.cert_expires ? new Date(p.cert_expires).toLocaleDateString('ru-RU') : '—'}</td></tr>`);
  return table(head,rows) + `<details><summary>Как читать замеры</summary>
    <p>DNS — поиск адреса, TCP — соединение, TLS — защищённое соединение.
    TTFB измеряется от начала запроса до первого байта ответа и включает эти этапы.
    Загрузка — чтение HTML после получения заголовков. Прочерк означает, что замера нет.</p></details>`;
}

function pageTable(pages) {
  const rows = pages.map(p => `<tr>${address(p)}
    <td>${esc(p.http)}</td><td>${esc(p.result)}
    ${p.reason || p.target ? `<small>${esc(p.reason || p.target)}</small>` : ''}</td>
    <td>${ms(p.response_ms)}</td>
    <td>${p.size_bytes == null ? '—' : num(p.size_bytes/1024)+' КБ'}</td>
    <td>${p.depth}</td></tr>`);
  return table(['Страница','HTTP','Статус','Ответ','HTML','Глубина'], rows,
    'В этой проверке нет доступных страниц с замерами.');
}

function errorTable(pages) {
  const rows = pages.filter(p => p.result === 'ошибка').map(p => `<tr>
    <td class="url">${esc(p.url)}</td><td>${esc(p.http)}</td>
    <td>${esc(p.reason)}</td><td class="url">${esc(p.source || 'Стартовая страница')}</td></tr>`);
  const files = (report.files?.items || []).filter(f => f.result === 'ошибка');
  const errors = table(['Страница','HTTP','Причина','Откуда ссылка'], rows,
    'Ошибок на страницах нет.');
  if (!files.length) return errors;
  return errors + '<h3 class="report-note">Ошибки файлов</h3>'
    + table(['Адрес','Тип','HTTP','Статус','Откуда ссылка'],files.map(fileRow));
}

function duplicateTable(groups, pages) {
  const count = pages.filter(p => p.text_hash).length;
  if (!count && pages.some(p => p.result === 'доступна'))
    return empty('В этом отчёте нет контрольных сумм. Запусти новую проверку.');
  if (count < 2) return empty('Для поиска дубликатов нужны две страницы с текстом в одном отчёте.');
  if (!groups.length) return empty('Среди проверенных страниц нет одинаковых текстов.');
  const rows = groups.flatMap((urls,i) => urls.map(url =>
    `<tr><td>${i+1}</td><td class="url">${esc(url)}</td></tr>`));
  return `<div class="report-note">Групп с одинаковым текстом — ${groups.length}.
    Сравниваем SHA-256 непустого текста без скриптов, стилей и лишних пробелов.</div>`
    + table(['Группа','Адрес страницы'],rows);
}

function fileRow(item) {
  const note = item.reason || item.mime || 'Тип не указан';
  const target = item.target ? `<small>→ ${esc(item.target)}</small>` : '';
  return `<tr><td class="url">${esc(item.url)}${target}</td>
    <td>${esc(item.kind)}</td><td>${esc(item.http)}</td>
    <td>${esc(item.result)}<small>${esc(note)}</small></td>
    <td class="url">${esc(item.source)}</td></tr>`;
}

function fileTable(files) {
  if (!files) return empty('В этой проверке файлы не проверялись. Включи проверку файлов и запусти обход.');
  const items = files.items;
  const failed = items.filter(f => f.result === 'ошибка').length;
  const skipped = items.filter(f => f.result === 'пропущен').length;
  let note = `Доступно ${items.length-failed-skipped} · Ошибок ${failed} · Пропущено ${skipped}.`;
  if (files.truncated) note += ' Показаны первые 10 адресов.';
  if (files.stopped) note += ' Сайт ограничил запросы (HTTP 429).';
  return `<div class="report-note">${note} Проверяем по заголовкам ответа.</div>`
    + table(['Адрес','Тип','HTTP','Статус','Откуда ссылка'],items.map(fileRow),
      files.stopped ? 'Обход остановлен.' : 'На проверенных страницах нет файлов с этого сайта.');
}

function editButton(page, first, second) {
  if (!page.changed) return '';
  return `<button class="text edits" data-url="${esc(page.url)}"
    data-first="${first}" data-second="${second}">Что изменилось?</button>`;
}

function editSide(group, side) {
  const before = side === 'before';
  const label = before ? 'Было' : 'Стало';
  const tag = before ? 'del' : 'ins';
  const parts = group.filter(p => p[side]).map(p => p.edited
    ? `<${tag}>${esc(p[side])}</${tag}>` : esc(p[side]));
  return `<div><strong>${label}</strong><p>${parts.join(' ') || '—'}</p></div>`;
}

function editContent(data) {
  if (!data.available) return empty('В одном из отчётов нет снимка текста. Сравни две проверки после обновления.');
  const fragments = data.groups.map(group =>
    `<div class="excerpt">${editSide(group,'before')}${editSide(group,'after')}</div>`);
  if (!fragments.length) fragments.push(empty('В сохранённой части текста различий нет.'));
  if (data.more) fragments.push('<p>Показаны первые 20 фрагментов.</p>');
  if (data.clipped) fragments.push('<p>Для сравнения доступны первые 64 000 символов.</p>');
  return fragments.join('');
}

async function showEdits({first,second,url}) {
  const params = new URLSearchParams({first,second,url});
  const data = await request('/text-diff?' + params);
  $('edit-title').textContent = `Изменения текста · №${first} → №${second}`;
  $('edit-url').textContent = url;
  $('excerpts').innerHTML = editContent(data);
  $('edits').showModal();
  $('edits').scrollTop = 0;
}

function tab(name) {
  const pages = report.pages;
  const slow = pages.filter(p => p.result === 'доступна' && p.response_ms != null)
    .sort((a,b) => b.response_ms-a.response_ms).slice(0,5);
  const draw = {pages:()=>pageTable(pages), net:()=>networkTable(pages),
    headers:()=>headersTable(pages), changes:()=>textTable(pages),
    duplicates:()=>duplicateTable(report.duplicates || [],pages),
    files:()=>fileTable(report.files),
    errors:()=>errorTable(pages), slow:()=>pageTable(slow)};
  document.querySelectorAll('[data-tab]').forEach(b => {
    b.classList.toggle('active',b.dataset.tab === name);
    b.setAttribute('aria-pressed', b.dataset.tab === name);
  });
  $('results').innerHTML = draw[name]();
}

function showReport(data) {
  report = data;
  const times = data.pages.filter(p => p.result === 'доступна' && p.response_ms != null)
    .map(p => p.response_ms);
  const average = times.length ? Math.round(times.reduce((a,b)=>a+b,0)/times.length) : null;
  const pairs = [['Страниц',data.total],['Доступно',data.counts['доступна'] || 0],
    ['Ошибок страниц',data.counts['ошибка'] || 0],['Средний ответ',ms(average)]];
  $('report').innerHTML = `<div class="row apart"><div>
    <h2>Результаты проверки №${data.id}</h2><div class="sub">${esc(data.url)} · ${date(data.started)} · ${num(data.elapsed_ms/1000)} с</div>
    </div><div class="downloads">
      <a class="button" href="/checks/${data.id}/export" download>↓ CSV</a>
      <a class="button" href="/checks/${data.id}/pdf" download>↓ PDF</a>
    </div></div>
    <div class="card">${metrics(pairs)}
    <div class="tabs"><button data-tab="pages">Страницы</button>
    <button data-tab="net">Диагностика сети</button>
    <button data-tab="headers">HTTP-заголовки</button>
    <button data-tab="changes">Текст</button>
    <button data-tab="duplicates">Дубликаты</button>
    <button data-tab="files">Файлы</button>
    <button data-tab="errors">Ошибки</button>
    <button data-tab="slow">Топ-5 медленных</button></div><div id="results"></div></div>`;
  const footer = document.createElement('div');
  footer.className = 'report-note';
  const fields = ['Лимит ' + (data.limit ?? 'без ограничений'),
    'Глубина ' + (data.depth ?? 'любая'), 'Параллельно ' + data.workers,
    'Осталось в очереди ' + data.pending];
  if (data.files) {
    const failures = data.files.items.filter(item => item.result === 'ошибка');
    fields.push(`Файлов в отчёте ${data.files.items.length}, ошибок ${failures.length}`);
  }
  if (data.sitemap) {
    const m = data.sitemap;
    fields.push(m.read == null ? 'Карта пропущена при этих настройках' :
      `Карт прочитано ${m.read}, добавлено адресов в очередь ${m.added}`);
    fields.push(...(m.warnings || []));
  }
  footer.textContent = fields.join(' · ');
  $('results').after(footer);
  tab('pages');
}

let socket, clock, liveState;

function progress() {
  const state = liveState;
  const seconds = ((state.paused || Date.now()) - state.start - state.idle) / 1000;
  const target = state.limit;
  $('elapsed').textContent = Math.floor(seconds) + ' с';
  $('counts').textContent = `Проверено ${state.count} из ${target} · Ошибок ${state.errors}`;
  $('bar').value = state.count / target;
  $('phase').textContent = state.paused ? 'Пауза' : state.phase;
}

function entry(data) {
  const row = document.createElement('li');
  const result = document.createElement('strong');
  result.textContent = [data.http,data.result,ms(data.response_ms)].filter(Boolean).join(' · ');
  row.append(result,document.createTextNode(data.url));
  $('events').prepend(row);
  if (data.result === 'ошибка') liveState.errors++;
  liveState.count = data.done;
  liveState.phase = 'Проверяем страницы';
}

function stateChange(data) {
  const state = liveState;
  if (data.type === 'page') entry(data);
  if (data.type === 'started') {
    $('pause').disabled = $('stop').disabled = false;
    state.phase = 'Ожидание запуска';
  }
  if (data.type === 'rules') state.phase = 'Читаем robots.txt';
  if (data.type === 'file') {
    state.phase = `Проверяем файлы · ${data.position} из ${data.total}`;
  }
  if (data.type === 'sitemap') state.phase = 'Читаем карту сайта';
  if (data.type === 'paused' && !state.paused) state.paused = Date.now();
  if (data.type === 'resumed' && state.paused) {
    state.idle += Date.now() - state.paused;
    state.paused = 0;
  }
  if (data.type === 'saving') {
    state.phase = 'Сохраняем отчёт';
    $('pause').disabled = $('stop').disabled = true;
  }
  $('pause').textContent = state.paused ? 'Продолжить' : 'Пауза';
  progress();
}

function stream(data) {
  return new Promise((resolve,reject) => {
    const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
    const channel = new WebSocket(`${protocol}://${location.host}/ws/checks`);
    socket = channel;
    channel.onopen = () => channel.send(JSON.stringify(data));
    channel.onmessage = event => {
      const update = JSON.parse(event.data);
      if (update.type === 'complete') resolve(update.id);
      else if (update.type === 'cancelled') resolve(null);
      else if (update.type === 'error') reject(Error(update.detail));
      else stateChange(update);
    };
    channel.onclose = () => reject(Error('Связь с сервером прервана. Проверь историю.'));
  });
}

function startLive(data) {
  busy = true;
  for (const input of $('scan').elements) input.disabled = true;
  $('pause').disabled = $('stop').disabled = true;
  $('pause').textContent = 'Пауза';
  $('notice').hidden = true;
  $('progress').hidden = false;
  $('events').replaceChildren();
  liveState = {count:0, errors:0, limit:data.depth ? data.limit : 1,
    start:Date.now(), paused:0, idle:0, phase:'Подключение'};
  progress();
  clock = setInterval(progress,1000);
}

function endLive() {
  clearInterval(clock);
  socket?.close();
  socket = null;
  busy = false;
  $('progress').hidden = true;
  for (const input of $('scan').elements) input.disabled = false;
}

async function scan(event) {
  event.preventDefault();
  if (busy) return error('Дождись завершения текущей проверки.');
  const data = Object.fromEntries(new FormData(event.target));
  for (const key of ['depth','limit','workers']) data[key] = Number(data[key]);
  data.sitemap = $('map').checked;
  data.files = $('files').checked;
  startLive(data);
  await perform(async () => {
    const id = await stream(data);
    if (id) showReport(await request('/checks/'+id));
    else $('notice').hidden = false;
  });
  endLive();
  if (location.hash === '#monitor') await perform(monitorView);
  if (location.hash === '#history') await perform(render);
}

$('pause').onclick = () => {
  if (socket?.readyState === WebSocket.OPEN)
    socket.send(liveState.paused ? 'resume' : 'pause');
};
$('stop').onclick = () => {
  if (socket?.readyState === WebSocket.OPEN) {
    $('stop').disabled = $('pause').disabled = true;
    socket.send('cancel');
  }
};

function changeText(value) {
  if (value == null) return 'Нет сравнения';
  return value ? 'Изменён' : 'Без изменений';
}

function headersTable(pages) {
  const list = ['Content-Type','Content-Encoding','Content-Length',
    'Cache-Control','Last-Modified','ETag'];
  return pages.map((p,i) => {
    const rows = list.map(k => `<dt>${k}</dt><dd>${esc(p.headers?.[k])}</dd>`);
    const cache = p.cache || 'Нет заголовков в этом отчёте';
    return `<details class="headers" ${i ? '' : 'open'}>
      <summary>${esc(p.url)}</summary><p>${esc(cache)}</p>
      <dl>${rows.join('')}</dl></details>`;
  }).join('');
}

function textTable(pages) {
  const rows = pages.map(p => {
    const state = p.text_hash && !p.previous_id ? 'Первый замер' : changeText(p.changed);
    return `<tr>${address(p)}<td>${state}${editButton(p,p.previous_id,report.id)}</td>
      <td>${p.previous_id ? '№'+p.previous_id : '—'}</td>
      <td><code title="${esc(p.text_hash)}">${esc(p.text_hash?.slice(0,12))}</code></td></tr>`;
  });
  return table(['Страница','Текст','Прошлый замер','SHA-256 (начало)'],rows)
    + `<div class="report-note">Сравниваем текст с последним успешным замером адреса.
      Скрипты, стили и лишние пробелы не учитываем. Чтобы увидеть фрагменты,
      нужны два замера со снимками текста. Локально сохраняем до 64 000 символов.</div>`;
}


function renderHistory() {
  const rows = historyRows.filter(r => !$('sites').value || r.url === $('sites').value);
  const html = rows.map(r => `<tr><td><input type="checkbox" value="${r.id}"
    aria-label="Сравнить проверку ${r.id}"></td><td>${date(r.started)}<small>№${r.id} · ${esc(r.origin)} · ${num(r.elapsed_ms/1000)} с</small></td>
    <td class="url">${esc(r.url)}</td><td>${r.total}</td><td>${r.counts['ошибка']||0}</td>
    <td><button class="compact" data-show="${r.id}">Открыть</button></td></tr>`);
  $('past').innerHTML = table(['','Дата','Адрес','Страниц','Ошибок',''],html,
    'Сохрани первую проверку, чтобы посмотреть её здесь.');
  selection();
}

function selection() {
  const checked = [...document.querySelectorAll('#past input:checked')];
  const ids = checked.map(input=>Number(input.value));
  const urls = historyRows.filter(r=>ids.includes(r.id)).map(r=>r.url);
  const valid = ids.length === 2 && urls[0] === urls[1];
  $('compare').disabled = !valid;
  $('guide').textContent = valid ? 'Выбраны две проверки.' : 'Для сравнения отметь две проверки одного сайта.';
  $('difference').replaceChildren();
  return ids;
}

async function compare() {
  const [first,second] = selection();
  const data = await request(`/compare?first=${first}&second=${second}`);
  const rows = data.pages.map(p => `<tr><td class="url">${esc(p.url)}</td>
    <td>${esc(p.before)} · ${ms(p.before_ms)}</td><td>${esc(p.after)} · ${ms(p.after_ms)}</td>
    <td>${p.delta_ms>0?'+':''}${ms(p.delta_ms)}${p.slower?' · замедление':''}</td>
    <td>${changeText(p.changed)}${editButton(p,data.before,data.after)}</td></tr>`);
  $('difference').innerHTML = `<div class="row apart"><h2>Проверки №${data.before} → №${data.after}</h2></div>
    <div class="card">${metrics([['Общие страницы',data.common],['Новые ошибки',data.new_errors.length],
      ['Исправлено',data.fixed.length],['Замедления',data.pages.filter(p=>p.slower).length]])}
    ${table(['Адрес','Было','Стало','Разница','Текст'],rows,'Нет общих проверенных страниц.')}</div>`;
  $('difference').scrollIntoView({block:'nearest'});
}

async function openReport(id) {
  const data = await request('/checks/'+id);
  showReport(data);
  const form = $('scan').elements;
  for (const key of ['url','limit','depth','workers']) {
    if (data[key] != null) form.namedItem(key).value = data[key];
  }
  $('map').checked = !!data.sitemap;
  $('files').checked = !!data.files;
  location.hash = 'check';
}

function statistic(s) {
  const outages = s.outages.map(o => `<p>Сбой с ${date(o.start)}.
    ${o.ongoing ? 'Восстановление пока не зафиксировано.' : 'Восстановление '+date(o.end)+'.'}
    По замерам ≈ ${num(o.seconds/60)} мин.</p>`).join('');
  const slow = s.slowdowns.map(x => `<p>${date(x.at)} · ответ замедлился с ${ms(x.before)} до ${ms(x.after)}</p>`).join('');
  const pairs = [['Доступность',s.availability==null?'—':num(s.availability)+' %'],
    ['Средний ответ',ms(s.avg_ms)],['Сбои',s.outages.length],['Замедления',s.slowdowns.length]];
  return `<div class="card"><div class="block"><h3 class="site-name">${esc(s.url)}</h3>
    <div class="sub">Успешных замеров ${s.successful} из ${s.total} · Последняя проверка ${date(s.last.started)}</div>
    </div>${metrics(pairs)}<details><summary>Подробности и события</summary>
    <p>Минимум ${ms(s.min_ms)} · Максимум ${ms(s.max_ms)}</p>
    ${outages}${slow}${!outages && !slow?'<p>Сбоев и замедлений не обнаружено.</p>':''}
    </details></div>`;
}

function renderWatch(stats) {
  const rows = watched.map(s => `<tr><td class="url">${esc(s.url)}</td>
    <td><button class="text" data-remove="${s.id}">Убрать из списка</button></td></tr>`);
  $('watch').innerHTML = table(['Адрес',''],rows,'Добавь адрес или импортируй список сайтов.');
  $('runAll').disabled = !rows.length || busy;
  $('stats').innerHTML = stats.map(statistic).join('') || empty('Пока нет замеров.');
}

async function monitorView() {
  const [targets,stats] = await Promise.all([request('/sites'),request('/statistics')]);
  watched = targets.sites;
  renderWatch(stats.sites);
}

async function runAll() {
  if (busy) return error('Дождись завершения текущей проверки.');
  const list = watched.slice();
  busy = $('runAll').disabled = true;
  try {
    for (const [index,s] of list.entries()) {
      $('imported').textContent = `Проверка ${index+1} из ${list.length} · ${s.url}`;
      await request('/checks',{url:s.url,limit:1,depth:0,workers:1});
    }
    $('imported').textContent = 'Проверено сайтов — '+list.length;
  } finally {
    busy = false;
    await monitorView();
  }
}

async function upload() {
  const file = $('file').files[0];
  if (!file) return;
  const data = new FormData();
  data.append('file',file);
  $('file').value = '';
  const result = await request('/import',data);
  $('imported').textContent = 'Адресов в файле без повторов — '+result.count;
  await monitorView();
}

async function render() {
  const version = ++generation;
  const hash = location.hash.slice(1);
  const page = Object.hasOwn(views,hash) ? hash : 'check';
  for (const key of Object.keys(views)) $(key).hidden = key !== page;
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash === '#'+page));
  [$('heading').textContent,$('hint').textContent] = views[page];
  document.title = views[page][0]+' · Обход';
  window.scrollTo(0,0);
  if (page === 'monitor') return monitorView();
  if (page === 'check' && report) return;
  const response = await request('/checks');
  if (version !== generation) return;
  historyRows = response.checks;
  if (page === 'history') {
    const urls = [...new Set(historyRows.map(r=>r.url))];
    $('sites').replaceChildren(new Option('Все сайты',''),...urls.map(url=>new Option(url,url)));
    renderHistory();
  } else if (!historyRows.length) {
    $('report').innerHTML = empty('Нажми «Запустить», чтобы получить первый отчёт.');
  } else {
    const result = await request('/checks/'+historyRows[0].id);
    if (!report && version === generation) showReport(result);
  }
}

$('scan').onsubmit = scan;
$('sites').onchange = renderHistory;
$('past').onchange = selection;
$('compare').onclick = () => perform(compare);
$('runAll').onclick = () => perform(runAll);
$('upload').onclick = () => $('file').click();
$('file').onchange = () => perform(upload);
$('target').onsubmit = event => {
  event.preventDefault();
  const form = event.target;
  perform(async () => {
    await request('/sites',Object.fromEntries(new FormData(form)));
    form.reset();
    $('imported').textContent = 'Адрес добавлен в список.';
    await monitorView();
  });
};
document.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  const action = button.dataset;
  if (action.tab) tab(action.tab);
  if (action.first) perform(()=>showEdits(action));
  if (action.show) perform(()=>openReport(action.show));
  if (action.remove) perform(async()=>{
    await request('/sites/'+action.remove,null,'DELETE');
    $('imported').textContent = 'Адрес убран из списка. История сохранена.';
    await monitorView();
  });
});
window.onhashchange = () => perform(render);
wave();
perform(render);
