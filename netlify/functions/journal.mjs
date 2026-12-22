import { getDatabase } from "@netlify/database";

const text = (v, n) => String(v ?? "").replace(/[<>&"'`]/g, "").slice(0, n);
const num = v => (Number.isFinite(+v) ? +v : 0);
const clean = r => ({
  id: text(r.id, 60), t: Math.trunc(num(r.t)), sym: text(r.sym, 12), tf: text(r.tf, 4),
  mode: text(r.mode, 6), signal: ["BUY", "SELL"].includes(r.signal) ? r.signal : "WAIT",
  e: num(r.e), sl: num(r.sl), tp: num(r.tp),
  result: ["TP", "SL"].includes(r.result) ? r.result : null, why: text(r.why, 400)
});

export default async req => {
  const db = getDatabase();
  if (req.method === "POST") {
    const body = await req.json().catch(() => null);
    if (!Array.isArray(body) || body.length > 50) return new Response("Bad request", { status: 400 });
    for (const r of body.map(clean).filter(r => r.id && r.t)) {
      // rekod asal tidak ditimpa; hanya hasil TP/SL dikemas kini
      await db.sql`INSERT INTO studies (id, t, data) VALUES (${r.id}, ${r.t}, ${JSON.stringify(r)}::jsonb)
        ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data
        WHERE studies.data->>'result' IS NULL AND EXCLUDED.data->>'result' IS NOT NULL`;
    }
    return new Response(null, { status: 204 });
  }
  const rows = await db.sql`SELECT data FROM studies ORDER BY t DESC LIMIT 100`;
  return Response.json(rows.map(x => x.data));
};

export const config = { path: "/api/journal" };
