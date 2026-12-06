import { useEffect, useRef } from 'react';
import { LoaderCircle } from 'lucide-react';

export default function Transcript({ messages = [], pending = false, highlightLast = false }) {
  const ref = useRef(null);
  const lastContent = messages.at(-1)?.content;
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    if (pending) box.scrollTop = box.scrollHeight;
    else if (box.lastElementChild) {
      if (highlightLast) {
        const frame = requestAnimationFrame(() => {
          box.scrollTop += box.lastElementChild.getBoundingClientRect().top - box.getBoundingClientRect().top;
          box.lastElementChild.focus({ preventScroll: true });
          box.scrollIntoView({ block: 'start' });
        });
        return () => cancelAnimationFrame(frame);
      }
      box.scrollTop += box.lastElementChild.getBoundingClientRect().top - box.getBoundingClientRect().top;
    }
  }, [messages.length, lastContent, pending, highlightLast]);
  return <div className="conversation" ref={ref} aria-label="채팅 내역" aria-busy={pending}>
    {messages.map((message, i) => <div key={i} tabIndex={-1} className={`bubble ${message.role}${highlightLast && !pending && i === messages.length - 1 && message.role === 'assistant' ? ' new-answer' : ''}`}>
      <small>{message.role === 'user' ? '나' : 'InstallONE'}</small><p>{message.content}</p>
    </div>)}
    {pending && <div className="bubble assistant pending-answer"><small>InstallONE</small><p><LoaderCircle className="spinner" size={18} aria-hidden="true"/>답변을 준비하고 있어요…</p></div>}
  </div>;
}
