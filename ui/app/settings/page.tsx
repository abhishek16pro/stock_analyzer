"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, post, put, type CredentialField } from "@/lib/api";
import { useToast } from "@/components/Toast";

export default function SettingsPage() {
  const toast = useToast();
  const [fields, setFields] = useState<CredentialField[]>([]);
  const [values, setValues] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ text: string; err?: boolean } | null>(null);
  const [saving, setSaving] = useState(false);

  async function load() {
    const { fields } = await api<{ fields: CredentialField[] }>("/api/config/credentials");
    setFields(fields);
    setValues(Object.fromEntries(fields.map((f) => [f.field, f.secret ? "" : f.value])));
  }
  useEffect(() => {
    load().catch((e) => setMsg({ text: (e as Error).message, err: true }));
  }, []);

  async function save(thenLogin: boolean) {
    // Only send changed values; blank secrets mean "keep current".
    const changed: Record<string, string> = {};
    for (const f of fields) {
      const v = (values[f.field] ?? "").trim();
      if (f.secret ? v !== "" : v !== f.value) changed[f.field] = v;
    }
    setSaving(true);
    try {
      if (Object.keys(changed).length) {
        await put("/api/config/credentials", changed);
        await load();
        setMsg({ text: "Saved to the database. Today's cached token was cleared." });
      } else {
        setMsg({ text: "Nothing changed." });
      }
      if (thenLogin) {
        await post("/api/login", { force: true });
        toast("Login queued: watch the Fyers badge in the header");
      }
    } catch (e) {
      setMsg({ text: (e as Error).message, err: true });
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p>
            Fyers API credentials used for the automatic TOTP login. Stored in this app&apos;s Postgres database
            (table <code>app_settings</code>), not in <code>.env</code>.
          </p>
        </div>
      </div>

      <div className="card">
        <h2>Fyers credentials</h2>
        <form
          className="form-grid"
          autoComplete="off"
          onSubmit={(e) => {
            e.preventDefault();
            save(false);
          }}
        >
          {fields.map((f) => (
            <FieldRow key={f.field} f={f} value={values[f.field] ?? ""} onChange={(v) => setValues((p) => ({ ...p, [f.field]: v }))} />
          ))}
        </form>
        <div className="row" style={{ marginTop: 14 }}>
          <button className="primary" disabled={saving} onClick={() => save(false)}>
            Save
          </button>
          <button disabled={saving} onClick={() => save(true)}>
            Save &amp; test login
          </button>
          {msg && <span className={msg.err ? "err-text" : "muted"}>{msg.text}</span>}
        </div>
      </div>

      <div className="card">
        <h2>Where things are configured</h2>
        <ul className="sub" style={{ paddingLeft: 18, margin: 0, lineHeight: 1.8 }}>
          <li>
            <b>Stocks</b>: chosen on <Link href="/instruments">Select stocks</Link> and stored in the Postgres table <code>subscriptions</code>.
          </li>
          <li>
            <b>History depth / resolutions / Redis limits</b>: <code>config/settings.yaml</code> (default 5 years daily + 1 year of 1-minute).
          </li>
          <li>
            <b>Schedule</b>: symbol list refresh 08:30, stream 09:00–15:35 (Auto mode), history refresh + verify 15:45 IST on weekdays.
          </li>
        </ul>
      </div>
    </>
  );
}

function FieldRow({ f, value, onChange }: { f: CredentialField; value: string; onChange: (v: string) => void }) {
  return (
    <>
      <label htmlFor={`cf-${f.field}`}>{f.label}</label>
      <input
        id={`cf-${f.field}`}
        type={f.secret ? "password" : "text"}
        value={value}
        placeholder={f.set ? (f.secret ? "saved · leave blank to keep" : "") : "not set"}
        onChange={(e) => onChange(e.target.value)}
      />
      <span className="cur">{f.secret ? (f.set ? f.value : "not set") : ""}</span>
    </>
  );
}
