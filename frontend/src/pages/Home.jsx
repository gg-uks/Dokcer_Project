import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../auth.jsx';
import { api } from '../api/client.js';
import { useAsync } from '../lib/useAsync.js';
import { State, Section, Tiles, Icons, cover } from '../components/ui.jsx';
import { CLEAR_LENGTHS, PLATFORM, won } from '../lib/format.js';

const More = ({ to, label }) => <Link to={to} className="more" aria-label={`${label} 전체 보기`}>›</Link>;

const BANNER_COUNT = 5; // 배너에 담는 게임 수
const BANNER_POOL = 100; // 인기 상위 몇 개 안에서 고를지

// 배너 선정: 인기 상위 게임 중 할인 중인 것을 할인율 높은 순으로. 할인율이 같으면 더 인기 있는 게임이 먼저다.
const pickBanner = (items) => items.filter((g) => g.discount_pct > 0).sort((a, b) => b.discount_pct - a.discount_pct).slice(0, BANNER_COUNT);

// 배너 넘기기: 화살표·점·터치 스와이프. 자동으로 넘기지 않는다.
function Carousel({ items }) {
  const track = useRef(null);
  const [at, setAt] = useState(0);
  const go = (i) => {
    const el = track.current;
    el.scrollTo({ left: ((i + items.length) % items.length) * el.clientWidth, behavior: 'smooth' });
  };
  return (
    <div className="carousel" aria-roledescription="carousel" aria-label="할인 중인 인기 게임">
      <div className="carousel-track" ref={track} onScroll={(e) => setAt(Math.round(e.target.scrollLeft / e.target.clientWidth))}>
        {items.map((g) => <Banner key={g.game_id} g={g} />)}
      </div>
      <button type="button" className="carousel-btn prev" onClick={() => go(at - 1)} aria-label="이전 게임">‹</button>
      <button type="button" className="carousel-btn next" onClick={() => go(at + 1)} aria-label="다음 게임">›</button>
      <div className="carousel-dots">
        {items.map((g, i) => (
          <button type="button" key={g.game_id} className={i === at ? 'on' : ''} onClick={() => go(i)} aria-label={`${i + 1}번째: ${g.name}`} />
        ))}
      </div>
    </div>
  );
}

// 배너 한 장
function Banner({ g }) {
  const scores = [
    g.positive_ratio != null && `긍정 리뷰 ${Math.round(g.positive_ratio * 100)}%`,
    g.critic_score != null && `평론가 ${g.critic_score}점`,
  ].filter(Boolean).join(' · ');
  return (
    <Link to={`/games/${g.game_id}`} className="banner">
      <div className="banner-bg" style={cover(g)} />
      <div className="banner-t">
        <h1>{g.name}</h1>
        {scores && <small>{scores}</small>}
        <p>{g.discount_pct}% 할인 중이에요</p>
        <p><s>{won(g.regular_krw)}</s><b>{won(g.price_krw)}</b></p>
        <span className="banner-btn">가격 비교하기</span>
      </div>
      <div className="banner-cover">
        <div className="banner-art" style={cover(g)} />
        <i className="sale-hole" />
        <svg className="sale-hang" viewBox="0 0 100 170" role="img" aria-label={`${g.discount_pct}% 할인`}>
          <path className="sale-body" d="M39 32H61L80 55V163Q80 167 76 167H24Q20 167 20 163V55Z" />
          <circle className="sale-eye" cx="50" cy="50" r="7" />
          <ellipse className="sale-loop" cx="50" cy="26" rx="13" ry="24" transform="rotate(15 50 50)" />
          <text transform="translate(50 112) rotate(-90)" dy="0.35em">-{g.discount_pct}%</text>
        </svg>
      </div>
    </Link>
  );
}

// 시간별 추천: 내 성향(보유 게임의 클리어 시간 중앙값, GET /api/me/taste의 preferred_length)에 맞는 탭을 먼저 보여 준다.
// 로그인·Steam 연동이 없거나 데이터가 적으면 '짧게'부터 보이고, 탭을 눌러 바꿀 수 있다.
function LengthPicks() {
  const { user, ready } = useAuth();
  const taste = useAsync(() => (user ? api.taste().catch(() => null) : Promise.resolve(null)), [user]);
  const [picked, setPicked] = useState(null);
  const mine = taste.data?.preferred_length || null;
  const tab = picked || (!ready || taste.loading ? null : mine || 'short'); // 로그인 확인이 끝나야 시작 탭을 정한다(깜빡임 방지)
  const list = useAsync(() => (tab ? api.games({ length: tab, sort: 'popular', size: 6 }) : Promise.resolve(null)), [tab]);
  const cur = CLEAR_LENGTHS.find((x) => x.key === tab);
  return (
    <Section
      title="시간별 추천 게임"
      sub={mine ? '내 플레이 성향에 맞춰 골랐어요' : '클리어까지 걸리는 시간 기준 (IGDB)'}
    >
      <div className="lp-bar">
      <div className="seg lp-tabs" role="tablist" aria-label="클리어까지 걸리는 시간">
        {CLEAR_LENGTHS.map((x) => (
          <button key={x.key} role="tab" aria-selected={tab === x.key} className={tab === x.key ? 'on' : ''} onClick={() => setPicked(x.key)}>
            {x.label}<small> {x.range}</small>{mine === x.key && <em className="lp-mine">내 성향</em>}
          </button>
        ))}
      </div>
      {tab && <Link to={`/search?length=${tab}&sort=popular`}>전체 보기</Link>}
      </div>
      <State s={tab ? list : { loading: true, data: null }} isEmpty={(d) => !d.items.length} emptyMsg={`${cur ? cur.label : ''} 끝낼 수 있는 게임이 아직 없어요.`}>
        {(d) => <Icons items={d.items.slice(0, 6)} extra={(g) => (g.time_to_beat_hours != null ? `클리어까지 약 ${g.time_to_beat_hours}시간` : null)} />}
      </State>
    </Section>
  );
}

export default function Home() {
  const deals = useAsync(() => api.deals(), []);
  const popular = useAsync(() => api.popular(), []);
  const top = useAsync(() => api.playersTop(), []);
  const rated = useAsync(() => api.games({ sort: 'rating', size: 6 }), []);
  const pool = useAsync(() => api.games({ sort: 'popular', size: BANNER_POOL }), []);
  const banner = pickBanner(pool.data?.items || []);
  const inBanner = new Set(banner.map((g) => g.game_id));

  return (
    <>
      <nav className="pf" aria-label="플랫폼별 보기">
        {Object.entries(PLATFORM).map(([k, v]) => <Link key={k} to={`/search?platform=${k}&sort=popular`}>{v}</Link>)}
      </nav>

      <div className="home">
        <div>
          {banner.length > 0 && (
            <Section title="인기 게임 특가" sub={`인기 ${BANNER_POOL}위 안에서 할인율이 가장 높은 ${banner.length}개예요`}>
              <Carousel items={banner} />
            </Section>
          )}

          <Section title="지금 할인 중" sub="PC 스토어와 콘솔 가격을 비교했어요" right={<More to="/search?sort=discount" label="할인 게임" />}>
            <State s={deals} isEmpty={(d) => !d.items.length} emptyMsg="지금 할인 중인 게임이 없어요.">
              {(d) => <Tiles items={d.items.filter((g) => !inBanner.has(g.game_id)).slice(0, 3)} />}
            </State>
          </Section>

          <Section title="인기 게임" right={<More to="/search?sort=popular" label="인기 게임" />}>
            <State s={popular}>{(d) => <Icons items={d.items.slice(0, 6)} />}</State>
          </Section>

          <LengthPicks />

          <Section title="평점 높은 게임" sub="평론가 점수 (IGDB 집계)" right={<More to="/search?sort=rating" label="평점 높은 게임" />}>
            <State s={rated} isEmpty={(d) => !d.items.length} emptyMsg="아직 보여 줄 게임이 없어요.">
              {(d) => <Tiles items={d.items.slice(0, 3)} extra={(g) => (g.critic_score != null ? `평론가 ${g.critic_score}점` : null)} />}
            </State>
          </Section>

          <Section title="지금 접속자가 많은 게임" sub="Steam 동시 접속자">
            <State s={top}>
              {(d) => <Icons items={d.items.slice(0, 6)} extra={(g) => (g.concurrent_players != null ? `${g.concurrent_players.toLocaleString('ko-KR')}명 접속 중` : null)} />}
            </State>
          </Section>
        </div>

      </div>
    </>
  );
}
