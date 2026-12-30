import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { History, RotateCcw } from "lucide-react";
import { ago } from "../format";
import { Card, ErrorBox, Skeleton } from "../ui";
import { settings, type ConfigFile, type ConfigFileInfo } from "./api";
import { Flash, Ghost, Primary, useFlash } from "./ui";

const GROUPS = ["О тебе", "Промпты"];

export default function Settings() {
  const [params, setParams] = useSearchParams();
  const [files, setFiles] = useState<ConfigFileInfo[] | null>(null);
  const [file, setFile] = useState<ConfigFile | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({}); // unsaved text survives switching between files
  const [showVersions, setShowVersions] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [problem, setProblem] = useState("");
  const [flash, setFlash] = useFlash();
  const name = params.get("file") ?? "candidate.md";

  const loadList = useCallback(() => settings.list().then(setFiles).catch((e) => setError(String(e))), []);
  useEffect(() => { loadList(); }, [loadList]);
  useEffect(() => {
    let stale = false;
    setShowVersions(false); setProblem(""); setFile(null);
    settings.get(name).then((f) => { if (!stale) setFile(f); }).catch((e) => { if (!stale) setError(String(e)); });
    return () => { stale = true; };
  }, [name]);

  const unsaved = Object.keys(drafts).length > 0;
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  const text = drafts[name] ?? file?.text ?? "";
  const dirty = name in drafts;

  function edit(value: string) {
    setProblem("");
    setDrafts((d) => {
      const { [name]: _, ...rest } = d;
      return value === file?.text ? rest : { ...rest, [name]: value };
    });
  }

  async function save() {
    if (!dirty || busy) return;
    setBusy(true); setProblem("");
    try {
      const saved = await settings.save(name, text);
      setFile(saved);
      setDrafts(({ [name]: _, ...rest }) => rest);
      setFlash("Сохранено");
      loadList();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  if (error) return <ErrorBox error={error} />;
  if (!files) return <Skeleton rows={5} />;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight">Настройки</h1>
      <div className="grid gap-6 md:grid-cols-[13rem_1fr]">
        <nav className="flex gap-1 overflow-x-auto [scrollbar-width:none] md:block md:space-y-5">
          {GROUPS.map((g) => (
            <div key={g} className="flex gap-1 md:block md:space-y-0.5">
              <div className="hidden px-2.5 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted md:block">{g}</div>
              {files.filter((f) => f.group === g).map((f) => (
                <button key={f.name} onClick={() => setParams({ file: f.name })}
                  className={`flex shrink-0 md:w-full items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-left text-sm transition ${f.name === name ? "bg-hover font-medium text-fg" : "text-muted hover:bg-hover hover:text-fg"}`}>
                  {f.title}
                  {f.name in drafts && <span className="size-1.5 rounded-full bg-accent" title="Не сохранено" />}
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className="min-w-0 space-y-3">
          {!file ? <Skeleton rows={6} /> : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <h2 className="font-medium">{file.title}</h2>
                  <div className="truncate font-mono text-xs text-muted">config/{file.name}</div>
                </div>
                <div className="flex items-center gap-1">
                  {!file.is_default && (
                    <Ghost onClick={() => settings.example(name).then((r) => edit(r.text)).catch((e) => setProblem(String(e)))}><RotateCcw size={14} />Вернуть пример</Ghost>
                  )}
                  {file.versions.length > 0 && <Ghost onClick={() => setShowVersions(!showVersions)} aria-expanded={showVersions}><History size={14} />История</Ghost>}
                  <Primary onClick={save} disabled={!dirty || busy} className="ml-1">Сохранить</Primary>
                </div>
              </div>

              {showVersions && (
                <Card className="max-h-56 overflow-y-auto p-1.5">
                  {file.versions.map((v) => (
                    <button key={v.id} onClick={() => settings.version(name, v.id).then((r) => { edit(r.text); setShowVersions(false); }).catch((e) => setProblem(String(e)))}
                      className="flex w-full items-center justify-between rounded-xl px-3 py-2 text-left text-sm hover:bg-hover">
                      <span>{new Date(v.at).toLocaleString("ru", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" })}</span>
                      <span className="text-xs text-muted">{ago(v.at)}</span>
                    </button>
                  ))}
                </Card>
              )}

              {problem && <div role="alert" className="rounded-xl bg-amber-bg px-3 py-2 text-sm text-amber-fg">{problem}</div>}

              <textarea value={text} onChange={(e) => edit(e.target.value)} spellCheck={false} aria-label={file.title}
                onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); } }}
                className="block h-[calc(100dvh-15rem)] min-h-80 w-full resize-none rounded-2xl border border-line bg-card p-4 font-mono text-[13px] leading-relaxed outline-none transition focus:border-accent focus:ring-4 focus:ring-accent/10" />
            </>
          )}
        </div>
      </div>
      <Flash msg={flash} />
    </div>
  );
}
