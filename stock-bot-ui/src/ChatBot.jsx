import React, { useState, useRef, useEffect } from "react";
const API_BASE = "http://127.0.0.1:5000";

const u = (n) => (n === null || n === undefined ? "—" : `${n} (unit of currency)`);

export default function ChatBot() {
  const [input, setInput] = useState("");
  const [msgs, setMsgs] = useState([{ role: "bot", text: "Ask stock basics or: price of RELIANCE.NS" }]);
  const listRef = useRef(null);
  useEffect(() => { listRef.current?.scrollTo(0, listRef.current.scrollHeight); }, [msgs]);

  async function send() {
    const q = input.trim(); if (!q) return;
    setMsgs(m => [...m, { role: "user", text: q }]); setInput("");
    try {
      const res = await fetch(`${API_BASE}/chat`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: q }) });
      const data = await res.json();
      let reply;
      if (data.ok && "price" in data) {
        reply =
`Symbol: ${data.symbol}
Price: ${u(data.price)}
Open:  ${u(data.open)}   High: ${u(data.high)}   Low: ${u(data.low)}
Prev close: ${u(data.prev_close)}`;
      } else if (data.ok && "answer" in data) {
        reply = data.answer;
      } else {
        reply = data.message || "Sorry, I couldn’t answer that.";
      }
      setMsgs(m => [...m, { role: "bot", text: reply }]);
    } catch {
      setMsgs(m => [...m, { role: "bot", text: "Network error. Is the Flask server running?" }]);
    }
  }
  const onKey = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };

  return (
    <div style={styles.wrap}>
      <div ref={listRef} style={styles.feed}>
        {msgs.map((m,i)=> <div key={i} style={{...styles.msg, ...(m.role==="user"?styles.user:styles.bot)}}>{m.text.split("\n").map((l,j)=><div key={j}>{l}</div>)}</div>)}
      </div>
      <div style={styles.row}>
        <textarea value={input} onChange={e=>setInput(e.target.value)} onKeyDown={onKey} placeholder="Ask: price of AAPL / RELIANCE.NS" style={styles.input} rows={2}/>
        <button onClick={send} style={styles.btn}>Send</button>
      </div>
    </div>
  );
}
const styles = { wrap:{maxWidth:720,margin:"20px auto",fontFamily:"Inter,system-ui,sans-serif"},
  feed:{border:"1px solid #ddd",borderRadius:8,padding:12,height:420,overflowY:"auto",background:"#fafafa"},
  msg:{padding:"8px 10px",borderRadius:8,margin:"8px 0",whiteSpace:"pre-wrap"},
  user:{background:"#d1e7ff"}, bot:{background:"#fff"},
  row:{display:"flex",gap:8,marginTop:10},
  input:{flex:1,padding:10,borderRadius:6,border:"1px solid #ccc",resize:"none"},
  btn:{padding:"0 16px",borderRadius:6,border:"1px solid #0b5ed7",background:"#0b5ed7",color:"#fff"} };
