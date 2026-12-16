"""Build the offline news dashboard from news.db."""

import html
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from storage import DB_FILE, get_last_successful_run, get_news

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_FILE = BASE_DIR / "news.html"
MOSCOW = ZoneInfo("Europe/Moscow")

PAGE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Крипто-новости</title>
<style>
:root{color-scheme:light dark;--bg:#f6f7f9;--panel:#fff;--text:#1c2430;--muted:#627083;--line:#e1e5ea;--accent:#1f5fbf;--bar:#79a8e8;--soft:#edf3fb}
@media(prefers-color-scheme:dark){:root{--bg:#14181f;--panel:#1c222b;--text:#e8ecf1;--muted:#9aa7b6;--line:#2e3743;--accent:#7fb0f5;--bar:#537eb9;--soft:#232b36}}
*{box-sizing:border-box}body{margin:0;padding:24px 16px 48px;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}main{max-width:1320px;margin:auto}h1{margin:0;font-size:26px}.muted{color:var(--muted)}.updated{margin:4px 0 18px;font-size:13px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:14px}.filters{display:flex;flex-wrap:wrap;gap:12px;align-items:end}label{display:flex;flex-direction:column;gap:4px;color:var(--muted);font-size:12px}select,input{min-height:38px;padding:6px 9px;font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--line);border-radius:6px}label.search{flex:1 1 210px}.date-fields{display:flex;gap:6px}.date-fields input{width:145px}button{min-height:36px;padding:6px 12px;background:var(--soft);color:var(--text);border:1px solid var(--line);border-radius:6px;cursor:pointer}button:hover{border-color:var(--accent)}.check{flex-direction:row;align-items:center;min-height:38px;white-space:nowrap}.check input{min-height:auto}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:14px}.stat{flex:1 1 145px;padding:11px 14px;background:var(--panel);border:1px solid var(--line);border-radius:8px}.stat b{display:block;font-size:22px}.stat span{color:var(--muted);font-size:12px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}.chart h2{font-size:15px;margin:0 0 10px}.bars{display:grid;gap:7px}.bar-row{display:grid;grid-template-columns:minmax(90px,145px) 1fr 42px;gap:8px;align-items:center;font-size:12px}.bar-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted)}.bar-track{height:13px;background:var(--soft);border-radius:4px;overflow:hidden}.bar-fill{height:100%;background:var(--bar);border-radius:4px}.bar-value{text-align:right;font-variant-numeric:tabular-nums}
.shown{margin:0 0 9px;color:var(--muted);font-size:12px}.table-wrap{overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:8px}table{width:100%;min-width:900px;border-collapse:collapse}th,td{padding:9px 11px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}th{position:sticky;top:0;background:var(--panel);color:var(--muted);font-size:12px;white-space:nowrap}tbody tr:hover{background:var(--soft)}tbody tr:last-child td{border-bottom:0}.nowrap{white-space:nowrap}.title{min-width:240px}.summary{display:block;max-width:560px;margin-top:4px;color:var(--muted);font-size:12px}.tags{display:flex;flex-wrap:wrap;gap:4px}.tag{padding:1px 6px;border-radius:10px;background:var(--soft);font-size:11px}.empty{padding:25px;text-align:center;color:var(--muted)}a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
@media(max-width:600px){body{padding:16px 10px 36px}h1{font-size:22px}.panel{padding:12px}.bar-row{grid-template-columns:95px 1fr 32px}}
</style>
</head><body><main>
<h1>Крипто-новости</h1>
<p class="updated">Страница собрана: <span id="built"></span> · последний успешный сбор: <span id="last-run"></span> (Москва)</p>
<section class="stats"><div class="stat"><b id="count-visible"></b><span>Новости в выборке</span></div><div class="stat"><b id="count-relevant"></b><span>Релевантные в выборке</span></div><div class="stat"><b id="count-russia"></b><span>Россия в выборке</span></div><div class="stat"><b id="count-world"></b><span>Мир в выборке</span></div></section>
<section class="panel filters" aria-label="Фильтры">
<label>Период<select id="period"><option value="24h">Последние 24 часа</option><option value="7d">Последние 7 дней</option><option value="custom">Произвольный период</option><option value="all">За всё время</option></select></label>
<label>Даты<div class="date-fields"><input id="date-from" type="date" aria-label="С даты"><input id="date-to" type="date" aria-label="По дату"></div></label>
<label>Рынок<select id="market"><option value="">Все</option><option value="russia">Россия</option><option value="international">Мир</option></select></label>
<label>Источник<select id="source"><option value="">Все</option></select></label>
<label>Тема<select id="topic"><option value="">Все темы</option><option>Регулирование</option><option>Стейблкоины</option><option>ЦФА</option></select></label>
<label class="check"><input id="regulator" type="checkbox"> Только регуляторы</label>
<label class="check"><input id="show-irrelevant" type="checkbox"> Показать нерелевантные</label>
<label class="search">Поиск по заголовку и описанию<input id="search" type="search" placeholder="Например, биткоин"></label>
<button id="reset" type="button">Сбросить фильтры</button>
</section>
<section class="charts"><div class="panel chart"><h2>Новости по дням</h2><div class="bars" id="days-chart"></div></div><div class="panel chart"><h2>По источникам</h2><div class="bars" id="sources-chart"></div></div><div class="panel chart"><h2>Россия и мир</h2><div class="bars" id="markets-chart"></div></div></section>
<p class="shown" id="shown" aria-live="polite"></p>
<div class="table-wrap"><table><thead><tr><th>Дата, Москва</th><th>Источник</th><th>Рынок</th><th>Тема</th><th>Новость</th></tr></thead><tbody id="rows"></tbody></table><p class="empty" id="empty" hidden>Ничего не найдено. Измените фильтры или поиск.</p></div>
</main><script>
const NEWS=__NEWS_DATA__, BUILT_AT=__BUILT_AT__, LAST_RUN=__LAST_RUN__;
const byId=id=>document.getElementById(id), fmt=new Intl.DateTimeFormat("ru-RU",{dateStyle:"short",timeStyle:"short",timeZone:"Europe/Moscow"});
function moscowDate(iso){return iso?fmt.format(new Date(iso)):"—"}
byId("built").textContent=moscowDate(BUILT_AT);byId("last-run").textContent=moscowDate(LAST_RUN);
const controls=["period","date-from","date-to","market","source","topic","regulator","show-irrelevant","search"].map(byId), rows=byId("rows");
function fillSources(){const selected=byId("source").value, market=byId("market").value;const names=[...new Set(NEWS.filter(n=>!market||n.market===market).map(n=>n.source))].sort((a,b)=>a.localeCompare(b,"ru"));byId("source").replaceChildren(new Option("Все",""),...names.map(n=>new Option(n,n)));byId("source").value=names.includes(selected)?selected:""}
function activeRange(){const now=new Date(BUILT_AT),p=byId("period").value;if(p==="24h")return [new Date(now-86400000),now];if(p==="7d")return [new Date(now-7*86400000),now];if(p==="custom"){const a=byId("date-from").value?new Date(byId("date-from").value+"T00:00:00+03:00"):null,b=byId("date-to").value?new Date(byId("date-to").value+"T23:59:59.999+03:00"):null;return[a,b]}return[null,null]}
function dateValue(n){return new Date(n.date_for_filter)}
function filtered(){const [from,to]=activeRange(),q=byId("search").value.trim().toLocaleLowerCase("ru"),market=byId("market").value,source=byId("source").value,topic=byId("topic").value;return NEWS.filter(n=>
(!market||n.market===market)&&(!source||n.source===source)&&(!byId("regulator").checked||n.source_type==="regulator")&&(!topic||n.topics.includes(topic))&&(byId("show-irrelevant").checked||n.is_relevant)&&(!from||dateValue(n)>=from)&&(!to||dateValue(n)<=to)&&(!q||(n.title+" "+n.summary).toLocaleLowerCase("ru").includes(q)))}
function barChart(target,entries){const el=byId(target);el.replaceChildren();if(!entries.length){el.textContent="Нет данных";el.className="bars muted";return}el.className="bars";const max=Math.max(...entries.map(x=>x[1]),1);for(const [label,value]of entries){const row=document.createElement("div");row.className="bar-row";const l=document.createElement("div");l.className="bar-label";l.textContent=label;const track=document.createElement("div");track.className="bar-track";const fill=document.createElement("div");fill.className="bar-fill";fill.style.width=(value/max*100)+"%";track.append(fill);const v=document.createElement("div");v.className="bar-value";v.textContent=value;row.append(l,track,v);el.append(row)}}
function addRow(n){const tr=rows.insertRow();const date=document.createElement("td");date.className="nowrap";date.textContent=n.published_at?moscowDate(n.published_at):"Дата неизвестна";tr.append(date);for(const value of [n.source,n.market==="russia"?"Россия":"Мир"]){const td=document.createElement("td");td.className="nowrap";td.textContent=value;tr.append(td)}const topicTd=document.createElement("td"),tags=document.createElement("div");tags.className="tags";n.topics.forEach(t=>{const tag=document.createElement("span");tag.className="tag";tag.textContent=t;tags.append(tag)});if(!n.is_relevant){const tag=document.createElement("span");tag.className="tag";tag.textContent="не релевантна";tags.append(tag)}topicTd.append(tags);tr.append(topicTd);const titleTd=document.createElement("td");titleTd.className="title";const a=document.createElement("a");a.href=n.url;a.target="_blank";a.rel="noopener noreferrer";a.textContent=n.title;titleTd.append(a);if(n.summary){const s=document.createElement("span");s.className="summary";s.textContent=n.summary;titleTd.append(s)}tr.append(titleTd)}
function render(){const list=filtered();rows.replaceChildren();list.forEach(addRow);byId("empty").hidden=list.length>0;byId("shown").textContent=`Показано ${list.length} из ${NEWS.length} новостей`;
byId("count-visible").textContent=list.length;byId("count-relevant").textContent=list.filter(n=>n.is_relevant).length;byId("count-russia").textContent=list.filter(n=>n.market==="russia").length;byId("count-world").textContent=list.filter(n=>n.market==="international").length;
const dayCounts={};for(const n of list){const d=dateValue(n);if(!Number.isNaN(d.getTime())){const key=new Intl.DateTimeFormat("en-CA",{timeZone:"Europe/Moscow",year:"numeric",month:"2-digit",day:"2-digit"}).format(d);dayCounts[key]=(dayCounts[key]||0)+1}}barChart("days-chart",Object.entries(dayCounts).sort((a,b)=>b[0].localeCompare(a[0])).slice(0,10).reverse());const sc={};for(const n of list)sc[n.source]=(sc[n.source]||0)+1;barChart("sources-chart",Object.entries(sc).sort((a,b)=>b[1]-a[1]).slice(0,8));barChart("markets-chart",[["Россия",list.filter(n=>n.market==="russia").length],["Мир",list.filter(n=>n.market==="international").length]])}
byId("market").addEventListener("change",()=>{fillSources();render()});for(const control of controls)control.addEventListener("input",render);for(const control of controls)control.addEventListener("change",render);byId("reset").addEventListener("click",()=>{byId("period").value="24h";byId("date-from").value="";byId("date-to").value="";byId("market").value="";byId("source").value="";byId("topic").value="";byId("regulator").checked=false;byId("show-irrelevant").checked=false;byId("search").value="";fillSources();render()});fillSources();render();
</script></body></html>"""


def main():
    if not DB_FILE.exists():
        raise SystemExit("База news.db не найдена. Сначала запустите парсер или migrate_news.py.")
    rows = get_news()
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = []
    for row in rows:
        published = row["published_at_utc"]
        filter_date = published or row["first_seen_at"]
        payload.append({
            "source": row["source"], "source_type": row["source_type"], "market": row["market"],
            "title": row["title"], "url": row["url"],
            "published_at": datetime.fromisoformat(published).astimezone(MOSCOW).isoformat() if published else None,
            "date_for_filter": filter_date,
            "summary": row["full_summary"][:300],
            "is_relevant": bool(row["is_relevant"]),
            "topics": json.loads(row["topics"] or "[]"),
        })
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    last_run = json.dumps(get_last_successful_run())
    page = (PAGE.replace("__NEWS_DATA__", data)
            .replace("__BUILT_AT__", json.dumps(built_at))
            .replace("__LAST_RUN__", last_run))
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=BASE_DIR,
            prefix=".news-", suffix=".html.tmp", delete=False,
        ) as file:
            temporary_path = file.name
            file.write(page)
        os.replace(temporary_path, OUTPUT_FILE)
        temporary_path = None
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
    print(f"Готово: {OUTPUT_FILE.name}, новостей: {len(rows)}")


if __name__ == "__main__":
    main()
