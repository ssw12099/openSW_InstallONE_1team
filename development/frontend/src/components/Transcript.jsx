import { useEffect, useRef } from 'react';
import { Bot, UserRound } from 'lucide-react';

export default function Transcript({ messages = [], pending = false, highlightLast = false, children }) {
  const ref = useRef(null);
  const lastContent = messages.at(-1)?.content;
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const reply = [...box.querySelectorAll(':scope > .bubble')].at(-1);
    if (pending) {
      const scrollToPending = () => { box.scrollTop = box.scrollHeight; };
      scrollToPending();
      const observer = new ResizeObserver(scrollToPending);
      observer.observe(box);
      return () => observer.disconnect();
    } else if (reply) {
      if (highlightLast) {
        const frame = requestAnimationFrame(() => {
          box.scrollTop += reply.getBoundingClientRect().top - box.getBoundingClientRect().top;
          reply.focus({ preventScroll: true });
          box.scrollIntoView({ block: 'start' });
        });
        return () => cancelAnimationFrame(frame);
      }
      box.scrollTop += reply.getBoundingClientRect().top - box.getBoundingClientRect().top;
    }
  }, [messages.length, lastContent, pending, highlightLast]);
  return <div className="conversation" ref={ref} role="region" aria-label="채팅 내역" aria-busy={pending} tabIndex={0}>
    {messages.map((message, i) => <div key={i} tabIndex={-1} className={`bubble ${message.role}${highlightLast && !pending && i === messages.length - 1 && message.role === 'assistant' ? ' new-answer' : ''}`}>
      <span className="chat-avatar" aria-hidden="true">{message.role === 'user' ? <UserRound size={18}/> : <Bot size={20}/>}</span>
      <small>{message.role === 'user' ? '나' : 'InstallONE'}</small><p>{message.content}</p>
    </div>)}
    {children}
    {pending && <div className="bubble assistant pending-answer turn-feedback pending" role="status" aria-live="polite"><span className="chat-avatar" aria-hidden="true"><Bot size={20}/></span><small>InstallONE</small><p><span className="typing-dots" aria-hidden="true"><i/><i/><i/></span>답변을 준비하고 있어요…</p></div>}
  </div>;
}
