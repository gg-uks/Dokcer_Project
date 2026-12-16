import { Link } from 'react-router-dom';
import { won, priceText, platformName, hueOf } from '../lib/format.js';

// useAsync 결과를 로딩·오류·빈 상태로 나눠 그린다.
export function State({ s, children, isEmpty, emptyMsg = '결과가 없어요.' }) {
  if (s.loading && !s.data) return <p className="muted pad">불러오는 중…</p>;
  if (s.error) return <p className="err pad">{s.error.message}</p>;
  if (!s.data) return null;
  if (isEmpty && isEmpty(s.data)) return <p className="muted pad">{emptyMsg}</p>;
  return children(s.data);
}

// 표지: cover_url(IGDB)이 있으면 이미지, 없으면 game_id로 만든 색 그라데이션.
export const cover = (g) => {
  const hue = hueOf(g.game_id);
  const grad = `linear-gradient(135deg, hsl(${hue} 60% 38%), hsl(${(hue + 40) % 360} 55% 18%))`;
  return g.cover_url
    ? { background: grad, backgroundImage: `url("${g.cover_url}"), ${grad}`, backgroundSize: 'cover', backgroundPosition: 'center' }
    : { background: grad };
};

export function GameCard({ g, extra }) {
  return (
    <Link to={`/games/${g.game_id}`} className="card">
      <div className={`cover${g.cover_url ? ' has-img' : ''}`} style={cover(g)}>
        {!g.cover_url && <span className="cover-t">{g.name}</span>}
        {g.discount_pct > 0 && <em className="badge">-{g.discount_pct}%</em>}
      </div>
      <div className="card-b">
        <strong className="ellip">{g.name}</strong>
        <small className="ellip muted">{g.platforms.map(platformName).join(' · ')}</small>
        <div className="price">
          {g.discount_pct > 0 && <s>{won(g.regular_krw)}</s>}
          <b>{priceText(g.price_krw, g.regular_krw)}</b>
        </div>
        {extra && <small className="muted">{extra}</small>}
      </div>
    </Link>
  );
}

// oneRow: 한 줄만 보여 준다(칸 수만큼만 남기고 나머지는 CSS로 숨김)
export const Grid = ({ items, extra, oneRow }) => (
  <div className={oneRow ? 'grid grid-one' : 'grid'}>{items.map((g) => <GameCard key={g.game_id} g={g} extra={extra?.(g)} />)}</div>
);

// 가격 한 줄: 할인율(있으면) + 현재가
const PriceLine = ({ g }) => (
  <span>{g.discount_pct > 0 && <em className="off">-{g.discount_pct}%</em>}{priceText(g.price_krw, g.regular_krw)}</span>
);

// 메인의 가로 타일(3칸)
export const Tiles = ({ items, extra }) => (
  <div className="tiles">
    {items.map((g) => (
      <Link key={g.game_id} to={`/games/${g.game_id}`} className="tile">
        <div className="tile-art">
          <div className="tile-bg" style={cover(g)} />
          <div className="tile-cover" style={cover(g)} />
        </div>
        <div className="tile-meta">
          <div className="tile-icon" style={cover(g)} />
          <div>
            <strong className="ellip">{g.name}</strong>
            <small className="ellip muted">{extra?.(g) || g.platforms.map(platformName).join(', ')}</small>
            <small className="pl"><PriceLine g={g} /></small>
          </div>
        </div>
      </Link>
    ))}
  </div>
);

// 메인의 정사각 아이콘 목록(6칸)
export const Icons = ({ items, extra }) => (
  <div className="icons">
    {items.map((g) => (
      <Link key={g.game_id} to={`/games/${g.game_id}`} className="icon">
        <div className="icon-art" style={cover(g)} />
        <strong>{g.name}</strong>
        <small className="pl"><PriceLine g={g} /></small>
        {extra?.(g) && <small>{extra(g)}</small>}
      </Link>
    ))}
  </div>
);

export const Section = ({ title, sub, right, children }) => (
  <section className="sec">
    <div className="sec-h"><h2>{title}{sub && <small>{sub}</small>}</h2>{right}</div>
    {children}
  </section>
);
