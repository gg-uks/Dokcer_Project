// 화면에서 쓰는 선 아이콘. 글자 색(currentColor)과 글자 크기를 따라간다.
const PATHS = {
  send: 'M21 3 3 10.5l7 2.5 2.5 7zM10 13 21 3',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  chat: 'M12 8V4M11 3.5h2M5 8h14v12H5zM2 12v4M22 12v4M9 12v1.5M15 12v1.5M9 17h6',
  close: 'M6 6l12 12M18 6L6 18',
  calendar: 'M4 6h16v14H4zM4 10h16M8 3v5M16 3v5',
  bell: 'M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 21h4',
  warning: 'M12 4 2 20h20zM12 10v4M12 17v.5',
  heart: 'M12 20 4.5 12.5a4.8 4.8 0 0 1 6.8-6.8l.7.7.7-.7a4.8 4.8 0 0 1 6.8 6.8z',
  thumbUp: 'M3 10h4v10H3zM7 11l4-7c1.5 0 2.5 1 2.5 2.5L13 10h6a2 2 0 0 1 2 2.3l-1.2 6A2 2 0 0 1 17.8 20H7',
  thumbDown: 'M3 4h4v10H3zM7 13l4 7c1.5 0 2.5-1 2.5-2.5L13 14h6a2 2 0 0 0 2-2.3l-1.2-6A2 2 0 0 0 17.8 4H7',
};

export default function Icon({ name, filled, label }) {
  return (
    <svg
      className="ic" viewBox="0 0 24 24" fill={filled ? 'currentColor' : 'none'} stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
      role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
