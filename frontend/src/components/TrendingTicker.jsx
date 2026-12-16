// 검색창 옆 실시간 검색어. 1위부터 3초마다 한 개씩 보여 주고, 누르면(또는 키보드로 열면) 10위까지 펼친다.
// 데이터: GET /api/search/trending (최근 1시간 순위 · 10분 전과 비교, 서버가 1분 캐시). 1분마다 다시 읽는다.
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';

const CHANGE = { up: '▲', down: '▼', same: '-', new: 'NEW' };
const CHANGE_TEXT = { up: '단계 올랐어요', down: '단계 내렸어요', same: '순위 변화 없음', new: '새로 들어왔어요' };
const ROTATE_MS = 3000;
const REFRESH_MS = 60000;

const Change = ({ t }) => (
  <i className={`chg ${t.change}`} title={t.rank_diff ? `${t.rank_diff}${CHANGE_TEXT[t.change]}` : CHANGE_TEXT[t.change]}>
    {CHANGE[t.change]}{t.rank_diff > 0 && ` ${t.rank_diff}`}
  </i>
);

export default function TrendingTicker() {
  const [items, setItems] = useState([]);
  const [at, setAt] = useState(0);
  const [open, setOpen] = useState(false);
  const box = useRef(null);

  useEffect(() => {
    let alive = true;
    const load = () => api.trending().then((r) => alive && setItems(r.items || [])).catch(() => {});
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);

  useEffect(() => {
    if (open || items.length < 2) return undefined;
    const t = setInterval(() => setAt((i) => (i + 1) % items.length), ROTATE_MS);
    return () => clearInterval(t);
  }, [open, items.length]);

  useEffect(() => {
    const close = (e) => box.current && !box.current.contains(e.target) && setOpen(false);
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  if (!items.length) return null;
  const cur = items[at % items.length];
  return (
    <div className="ticker" ref={box} onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
      <button type="button" className="ticker-btn" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label="실시간 검색어 펼치기">
        <b>{cur.rank}</b>
        <span key={cur.rank} className="ticker-q">{cur.query}</span>
        <span className="ticker-arrow" aria-hidden="true">{open ? '▴' : '▾'}</span>
      </button>
      {open && (
        <div className="ticker-panel">
          <p className="ticker-title">실시간 검색어 <small>최근 1시간</small></p>
          <ol className="rank">
            {items.map((t) => (
              <li key={t.rank}>
                <b>{t.rank}</b>
                <Link to={`/search?q=${encodeURIComponent(t.query)}`} onClick={() => { api.event('search', { query: t.query }); setOpen(false); }}>{t.query}</Link>
                <Change t={t} />
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}
