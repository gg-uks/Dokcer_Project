import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { api } from '../api/client.js';
import { useAuth } from '../auth.jsx';
import TrendingTicker from './TrendingTicker.jsx';

// 상단 탭. 주소의 정렬 값으로 지금 탭을 표시한다.
const TABS = [['/', '홈'], ['/search?sort=discount', '할인'], ['/search?sort=popular', '인기'], ['/search?sort=rating', '평점']];

// 최근 검색어: 이 브라우저에만 저장한다(서버로 보내지 않는다). 새 검색어가 맨 위, 최대 RECENT_MAX개.
const RECENT_KEY = 'gamenuri_recent_searches';
const RECENT_MAX = 8;
const loadRecent = () => {
  try { const v = JSON.parse(localStorage.getItem(RECENT_KEY)); return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : []; } catch { return []; }
};
const storeRecent = (list) => { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch { /* 저장할 수 없는 브라우저면 넘어간다 */ } };

export default function Header() {
  const nav = useNavigate();
  const { pathname, search } = useLocation();
  const sort = new URLSearchParams(search).get('sort');
  const isOn = (to) => (to === '/' ? pathname === '/' : pathname === '/search' && to.endsWith(`sort=${sort}`));
  const { user, logout } = useAuth();
  const [q, setQ] = useState('');
  const [sugg, setSugg] = useState([]);
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const [recent, setRecent] = useState(loadRecent);
  const keep = (list) => { setRecent(list); storeRecent(list); };
  const remember = (word) => keep([word, ...recent.filter((x) => x !== word)].slice(0, RECENT_MAX));

  // 화면이 바뀌면 검색창을 비운다. 검색 결과 화면에서는 지금 검색어를 보여 준다.
  useEffect(() => {
    setQ(pathname === '/search' ? new URLSearchParams(search).get('q') || '' : '');
    setOpen(false);
  }, [pathname, search]);

  useEffect(() => {
    if (!q.trim()) { setSugg([]); return; }
    const t = setTimeout(() => api.autocomplete(q).then((r) => setSugg(r.items)).catch(() => {}), 200);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const close = (e) => box.current && !box.current.contains(e.target) && setOpen(false);
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  const submit = (e) => {
    e.preventDefault();
    if (!q.trim()) return;
    api.event('search', { query: q.trim() });
    remember(q.trim());
    setOpen(false);
    nav(`/search?q=${encodeURIComponent(q.trim())}`);
  };

  return (
    <header className="hdr">
      <div className="wrap hdr-in">
        <Link to="/" className="logo">겜<span>누리</span></Link>
        <nav className="gnb" aria-label="주 메뉴">
          {TABS.map(([to, label]) => <Link key={to} to={to} className={isOn(to) ? 'on' : ''}>{label}</Link>)}
        </nav>
        <form className="searchbox" onSubmit={submit} ref={box}>
          <input
            value={q} placeholder="게임 검색 (예: 엘든, 발더스)"
            onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
            onKeyDown={(e) => e.key === 'Escape' && setOpen(false)} autoComplete="off"
            aria-label="게임 검색"
          />
          <button>검색</button>
          {open && !q.trim() && recent.length > 0 && (
            <div className="sugg">
              <div className="recent-head">
                <span>최근 검색어</span>
                <button type="button" onClick={() => keep([])}>전체 삭제</button>
              </div>
              <ul>
                {recent.map((word) => (
                  <li key={word}>
                    <Link to={`/search?q=${encodeURIComponent(word)}`} onClick={() => { remember(word); setOpen(false); }}>{word}</Link>
                    <button type="button" onClick={() => keep(recent.filter((x) => x !== word))} aria-label={`${word} 삭제`}>×</button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {open && q.trim() && sugg.length > 0 && (
            <ul className="sugg">
              {sugg.map((s) => (
                <li key={s.game_id}>
                  <Link to={`/games/${s.game_id}`} onClick={() => { remember(s.name); setOpen(false); setQ(''); }}>
                    {s.name} <small>{s.name_en}</small>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </form>
        <TrendingTicker />
        <nav className="menu">
          {user ? (
            <>
              <NavLink to="/me">마이페이지</NavLink>
              <button className="link" onClick={async () => { await logout(); nav('/'); }}>로그아웃</button>
            </>
          ) : (
            <NavLink to="/login">로그인</NavLink>
          )}
        </nav>
      </div>
    </header>
  );
}
