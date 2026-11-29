import { useEffect, useRef } from 'react';

export default function Transcript({ messages = [] }) {
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [messages.length]);
  return <div className="conversation" ref={ref} aria-label="채팅 내역">
    {messages.map((message, i) => <div key={i} className={`bubble ${message.role}`}>
      <small>{message.role === 'user' ? '나' : 'InstallONE'}</small><p>{message.content}</p>
    </div>)}
  </div>;
}
