// 오른쪽 아래 챗봇 창. 답변은 api.chat 이 가져온다 (형식은 client.js 참고 · 챗봇 API 확정 전 임시).
// 대화는 화면을 옮겨도 남고, 새로고침하면 지워진다.
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client.js';
import Icon from './Icon.jsx';

const EXAMPLES = ['요즘 할인하는 RPG 알려줘', '엘든 링 지금 사도 돼?', '짧게 끝낼 수 있는 게임 추천해줘'];
const HISTORY_SIZE = 10; // 서버에 함께 보낼 직전 대화 수

export default function ChatBot() {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [messages, setMessages] = useState([]); // { role: 'user' | 'assistant', content, error? }
  const [busy, setBusy] = useState(false);
  const end = useRef(null);

  useEffect(() => { if (open) end.current?.scrollIntoView({ block: 'end' }); }, [open, messages, busy]);

  async function send(message) {
    const q = message.trim();
    if (!q || busy) return;
    const history = messages.filter((m) => !m.error).slice(-HISTORY_SIZE).map(({ role, content }) => ({ role, content }));
    setMessages((m) => [...m, { role: 'user', content: q }]);
    setText('');
    setBusy(true);
    try {
      const { reply } = await api.chat(q, history);
      if (!reply) throw new Error('empty reply');
      setMessages((m) => [...m, { role: 'assistant', content: reply }]);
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
        <strong>겜누리 챗봇</strong>
        <button type="button" onClick={() => setOpen(false)} aria-label="챗봇 닫기"><Icon name="close" /></button>
      </header>
      <div className="chat-body" aria-live="polite">
        {messages.length === 0 && (
          <div className="chat-start">
            <p>게임 가격이나 살 때를 물어보세요.</p>
            {EXAMPLES.map((q) => <button type="button" key={q} onClick={() => send(q)}>{q}</button>)}
          </div>
        )}
        {messages.map((m, i) => (
          <p key={i} className={`chat-msg ${m.role}${m.error ? ' error' : ''}`}>{m.content}</p>
        ))}
        {busy && <p className="chat-msg assistant muted">답변을 쓰는 중…</p>}
        <div ref={end} />
      </div>
      <form className="chat-form" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="메시지 입력" aria-label="메시지" maxLength={500} autoFocus />
        <button type="submit" disabled={busy || !text.trim()}>보내기</button>
      </form>
    </section>
  );
}
