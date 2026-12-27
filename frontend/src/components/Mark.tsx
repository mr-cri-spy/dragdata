export function Mark({ size = 26 }: { size?: number }) {
  return (
    <svg className="brand-mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="7" fill="#22324a" />
      <path d="M9 22 L16 10 L23 19 M9 22 L23 19" stroke="#8fb0f0" strokeWidth="1.6" fill="none" />
      <circle cx="9" cy="22" r="3.2" fill="#6b98f2" />
      <circle cx="16" cy="10" r="3.2" fill="#3fc1b4" />
      <circle cx="23" cy="19" r="3.2" fill="#e3e8ef" />
    </svg>
  );
}
