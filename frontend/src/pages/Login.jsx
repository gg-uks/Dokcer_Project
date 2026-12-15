import { useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth.jsx';
import { API_MODE } from '../api/client.js';

// 구글 로그인 버튼용 공식 'G' 로고 (4색)
function GoogleG() {
  return (
    <svg className="google-g" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

export default function Login() {
  const { user, login } = useAuth();
  const nav = useNavigate();
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/me" replace />;

  return (
    <div className="login">
      <i className="sale-hole" />
      <svg className="sale-hang" viewBox="0 0 100 170" role="img" aria-label="무료">
        <path className="sale-body" d="M39 32H61L80 55V163Q80 167 76 167H24Q20 167 20 163V55Z" />
        <circle className="sale-eye" cx="50" cy="50" r="7" />
        <path className="sale-loop" d="M50 50C40 38 50 20 62 4C70 14 58 36 51 50" />
        <text transform="translate(50 112) rotate(-90)" dy="0.35em">무료</text>
      </svg>
      <div className="login-logo">겜<span>누리</span></div>
      <h1>겜누리 시작하기</h1>
      <ul className="login-perks">
        <li>마음에 드는 게임을 찜해 두고 모아 봐요</li>
        <li>목표 가격이 되면 알림을 받아요</li>
        <li>맞춤 추천을 받아요</li>
      </ul>
      <button className="google" disabled={busy} onClick={async () => { setBusy(true); await login(); nav('/me'); }}>
        <GoogleG /> {busy ? '이동하는 중…' : '구글로 계속하기'}
      </button>
      {API_MODE === 'mock' && (
        <small className="muted">
          지금은 목(mock) 모드라 실제 구글 로그인 없이 테스트 계정으로 로그인돼요.
          real 모드에서는 <code>/api/auth/google/login</code>으로 이동합니다.
        </small>
      )}
    </div>
  );
}
