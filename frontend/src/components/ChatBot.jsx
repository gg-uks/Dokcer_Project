// 오른쪽 아래 챗봇 창. 답변은 api.chat 이 가져온다 (요청·응답 형식은 docs/contracts/api.md 챗봇 절).
// 대화는 화면을 옮겨도 남고, 새로고침하면 지워진다.
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';
import Icon from './Icon.jsx';

const EXAMPLES = ['요즘 할인하는 RPG 알려줘', '엘든 링 지금 사도 돼?', '짧게 끝낼 수 있는 게임 추천해줘'];
const SLOW_MS = 4000; // 이 시간이 지나도 답이 없으면 안내
const HISTORY_SIZE = 10; // 서버에 함께 보낼 직전 대화 수

// 답에 딸린 이동 링크: 추천 게임 목록, 없으면 질문한 게임. 기능 소개는 바로 가기.
function toLinks(items, link, gameId) {
  const games = items.map((g) => ({ to: `/games/${g.game_id}`, label: `${g.name} 보기` }));
  if (!games.length && gameId) games.push({ to: `/games/${gameId}`, label: '게임 상세 보기' });
  return link ? [...games, { to: link, label: '바로 가기' }] : games;
}

// 답 안의 '1. 게임명 - 가격·할인율…' 줄은 이름(굵게)과 설명 두 줄짜리 목록으로 바꿔 그린다. 나머지 줄은 글 그대로.
const ROW = /^\d+\. (.+) - (.+)$/;
function Reply({ text }) {
  const blocks = [];
  for (const line of text.split('\n')) {
    const m = ROW.exec(line);
    const last = blocks[blocks.length - 1];
    if (m) {
      if (last?.rows) last.rows.push(m); else blocks.push({ rows: [m] });
    } else if (last && !last.rows) last.text += `\n${line}`;
    else blocks.push({ text: line });
  }
  return blocks.map((b, i) => (b.rows
    ? <ul key={i} className="chat-list">{b.rows.map(([, name, info], j) => <li key={j}><b>{name}</b><small>{info}</small></li>)}</ul>
    : <span key={i}>{b.text}</span>));
}

// 챗봇 프로필 (대화 속 답변 옆, 창 머리와 같은 로봇)
const Avatar = () => <span className="chat-avatar sm"><Icon name="chat" /></span>;

export default function ChatBot() {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [messages, setMessages] = useState([]); // { role: 'user' | 'assistant', content, error? }
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false); // 답이 늦어질 때 안내
  const end = useRef(null);

  useEffect(() => { if (open) end.current?.scrollIntoView({ block: 'end' }); }, [open, messages, busy]);

  // 답을 기다리는 중 SLOW_MS가 지나면 안내를 보여 준다 (무료 AI 한도에 걸리면 서버가 기다렸다 다시 시도한다)
  useEffect(() => {
    if (!busy) { setSlow(false); return undefined; }
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [busy]);

  async function send(message) {
    const q = message.trim();
    if (!q || busy) return;
    const history = messages.filter((m) => !m.error).slice(-HISTORY_SIZE).map(({ role, content, game_id }) => ({ role, content, game_id }));
    setMessages((m) => [...m, { role: 'user', content: q }]);
    setText('');
    setBusy(true);
    try {
      const { reply, items = [], link, game_id } = await api.chat(q, history);
      if (!reply) throw new Error('empty reply');
      setMessages((m) => [...m, { role: 'assistant', content: reply, game_id, links: toLinks(items, link, game_id) }]);
    } catch (e) {
      const content = e.status === 404 ? '챗봇은 아직 준비 중이에요.' : '답변을 받지 못했어요. 잠시 후 다시 물어봐 주세요.';
      setMessages((m) => [...m, { role: 'assistant', content, error: true }]);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" className="chat-fab" onClick={() => setOpen(true)} aria-label="챗봇 열기">
        <Icon name="chat" />
      </button>
    );
  }
  return (
    <section className="chat" aria-label="겜누리 챗봇" onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
      <header className="chat-head">
        <span className="chat-avatar"><Icon name="chat" /></span>
        <div>
          <strong>겜누리 챗봇</strong>
          <small>가격 · 구매 시점 · 사양을 물어보세요</small>
        </div>
        <button type="button" onClick={() => setOpen(false)} aria-label="챗봇 닫기"><Icon name="close" /></button>
      </header>
      <div className="chat-body" aria-live="polite">
        {messages.length === 0 && (
          <>
            <div className="chat-row assistant">
              <Avatar />
              <div className="chat-col"><p className="chat-msg assistant">안녕하세요! 게임 가격이나 지금 사도 되는지 궁금하면 물어보세요.</p></div>
            </div>
            <div className="chat-ex">
              {EXAMPLES.map((q) => <button type="button" key={q} onClick={() => send(q)}>{q}</button>)}
            </div>
          </>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`chat-row ${m.role}`}>
            {m.role === 'assistant' && <Avatar />}
            <div className="chat-col">
              <div className={`chat-msg ${m.role}${m.error ? ' error' : ''}`}>{m.role === 'assistant' ? <Reply text={m.content} /> : m.content}</div>
              {m.links?.length > 0 && (
                <div className="chat-links">
                  {m.links.map((l) => <Link key={l.to} to={l.to} className="chat-link">{l.label}</Link>)}
                </div>
              )}
            </div>
          </div>
        ))}
        {busy && (
          <div className="chat-row assistant">
            <Avatar />
            <div className="chat-col">
              <p className="chat-msg assistant chat-typing" aria-label="답변을 쓰는 중"><i /><i /><i /></p>
              {slow && <small className="muted">응답에 시간이 걸릴 수 있어요.</small>}
            </div>
          </div>
        )}
        <div ref={end} />
      </div>
      <form className="chat-form" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="메시지를 입력하세요" aria-label="메시지" maxLength={500} autoFocus />
        <button type="submit" disabled={busy || !text.trim()} aria-label="보내기"><Icon name="send" /></button>
      </form>
      <p className="chat-note">AI 답변은 참고용이에요. 가격은 게임 상세에서 확인하세요.</p>
    </section>
  );
}
