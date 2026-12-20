import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { API_BASE, getAccessToken, type LineageField } from "../api";

// Served directly from frontend/public/pdf.worker.min.mjs (exact version match)
pdfjsLib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

type PdfCacheMap = Map<string, pdfjsLib.PDFDocumentProxy>;

interface Props {
  field: LineageField | null;
}

export const PdfSourceViewer: React.FC<Props> = ({ field }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const bboxRef = useRef<HTMLDivElement | null>(null);
  const pdfCache = useRef<PdfCacheMap>(new Map());
  const renderTaskRef = useRef<pdfjsLib.RenderTask | null>(null);

  const [scale, setScale] = useState(1.0);
  const [pageNum, setPageNum] = useState<number>(field?.pdf_page || 1);
  const [numPages, setNumPages] = useState<number>(0);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [bboxRect, setBboxRect] = useState<{ left: number; top: number; width: number; height: number } | null>(null);

  useEffect(() => {
    if (field?.pdf_page) {
      setPageNum(field.pdf_page);
    }
  }, [field?.field_id, field?.pdf_page]);

  useEffect(() => {
    let cancelled = false;

    async function render() {
      if (!field || !canvasRef.current) return;
      setLoading(true);
      setErr(null);
      setBboxRect(null);

      try {
        if (renderTaskRef.current) {
          try {
            renderTaskRef.current.cancel();
          } catch {
            // ignore cancellation exception
          }
          renderTaskRef.current = null;
        }

        const url = `${API_BASE}/api/v1/documents/${field.source_doc_id}/stream`;
        const token = getAccessToken();
        const cacheKey = `${url}::${token ? token.slice(-12) : "anon"}`;
        let pdf = pdfCache.current.get(cacheKey);
        if (!pdf) {
          const loadingTask = pdfjsLib.getDocument({
            url,
            httpHeaders: token ? { Authorization: `Bearer ${token}` } : undefined,
            withCredentials: false,
          });
          pdf = await loadingTask.promise;
          pdfCache.current.set(cacheKey, pdf);
        }

        if (cancelled) return;
        setNumPages(pdf.numPages);

        const safePage = Math.min(Math.max(1, pageNum || 1), pdf.numPages);
        const page = await pdf.getPage(safePage);
        if (cancelled || !canvasRef.current) return;

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, viewport.width, viewport.height);

        const task = page.render({
          canvasContext: ctx,
          canvas,
          viewport,
        } as any);
        renderTaskRef.current = task;
        await task.promise;
        renderTaskRef.current = null;

        if (cancelled) return;

        if (field.bbox && safePage === field.pdf_page) {
          const baseW = field.bbox.pageWidth || viewport.width / scale;
          const baseH = field.bbox.pageHeight || viewport.height / scale;
          const sx = viewport.width / baseW;
          const sy = viewport.height / baseH;

          const rx = field.bbox.x0 * sx;
          const ry = field.bbox.y0 * sy;
          const rw = Math.max(18, (field.bbox.x1 - field.bbox.x0) * sx);
          const rh = Math.max(12, (field.bbox.y1 - field.bbox.y0) * sy);

          setBboxRect({
            left: Math.max(0, rx - 4),
            top: Math.max(0, ry - 3),
            width: rw + 8,
            height: rh + 6,
          });
        }
      } catch (e: any) {
        if (!cancelled && e?.name !== "RenderingCancelledException") {
          setErr(e?.message || "Could not render PDF page");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void render();

    return () => {
      cancelled = true;
      if (renderTaskRef.current) {
        try {
          renderTaskRef.current.cancel();
        } catch {
          // ignore
        }
      }
    };
  }, [field, pageNum, scale]);

  useEffect(() => {
    if (bboxRect && bboxRef.current) {
      bboxRef.current.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
    }
  }, [bboxRect, field?.field_id, pageNum, scale]);

  return (
    <div className="flex flex-col h-full bg-[#09090D]">
      <div className="px-3.5 py-2 border-b border-white/[0.08] bg-[#12121A] flex flex-wrap items-center justify-between gap-2 text-xs font-mono text-zinc-200">
        <div className="flex items-center gap-1.5 min-w-0">
          <button
            onClick={() => setPageNum((p) => Math.max(1, p - 1))}
            disabled={pageNum <= 1}
            className="px-2 py-1 rounded-lg bg-[#181822] hover:bg-[#222230] border border-white/10 disabled:opacity-40"
          >
            Prev
          </button>
          <input
            type="number"
            min={1}
            max={numPages || 1}
            value={pageNum}
            onChange={(e) => {
              const v = parseInt(e.target.value, 10);
              if (!Number.isNaN(v) && v >= 1 && (!numPages || v <= numPages)) setPageNum(v);
            }}
            className="w-14 px-2 py-1 rounded-lg bg-[#09090D] border border-white/15 focus:border-[#EC691F] text-center text-white outline-none"
          />
          <span className="text-zinc-400">/ {numPages || "—"}</span>
          <button
            onClick={() => setPageNum((p) => Math.min(numPages || p, p + 1))}
            disabled={!numPages || pageNum >= numPages}
            className="px-2 py-1 rounded-lg bg-[#181822] hover:bg-[#222230] border border-white/10 disabled:opacity-40"
          >
            Next
          </button>
        </div>

        <div className="flex items-center gap-1">
          {[0.75, 1.0, 1.25, 1.5].map((z) => (
            <button
              key={z}
              onClick={() => setScale(z)}
              className={`px-2 py-1 rounded-lg border text-[10.5px] transition-colors ${
                Math.abs(scale - z) < 0.05
                  ? "bg-[#EC691F] border-[#EC691F] text-white font-bold"
                  : "bg-[#181822] border-white/10 text-zinc-300 hover:border-[#EC691F]/50"
              }`}
            >
              {Math.round(z * 100)}%
            </button>
          ))}
        </div>
      </div>

      <div
        ref={containerRef}
        className="flex-1 overflow-auto p-5 flex justify-center items-start relative bg-[#09090D]"
      >
        {loading && (
          <div className="absolute top-3 right-4 z-10 px-3 py-1.5 rounded-lg bg-[#12121A] border border-white/10 text-zinc-300 text-xs font-mono">
            Jumping to PDF page &amp; highlighting cell...
          </div>
        )}
        {err ? (
          <div className="p-4 rounded-xl bg-[#12121A] border border-rose-500/40 text-rose-300 text-xs font-mono max-w-lg space-y-1">
            <div className="font-bold">PDF render error:</div>
            <div>{err}</div>
            <div className="text-zinc-400 pt-1">
              Check: (1) FastAPI running on {API_BASE}, (2) signed in with valid role access, (3) frontend/public/pdf.worker.min.mjs exists.
            </div>
          </div>
        ) : !field ? (
          <div className="p-6 rounded-xl bg-[#12121A] border border-white/10 text-zinc-300 text-xs font-mono">
            Select a metric row or extracted field to inspect its source PDF cell.
          </div>
        ) : (
          <div className="relative inline-block">
            <canvas
              ref={canvasRef}
              className="rounded shadow-2xl border border-white/10 bg-white block"
            />
            {bboxRect && (
              <div
                ref={bboxRef}
                style={{
                  left: `${bboxRect.left}px`,
                  top: `${bboxRect.top}px`,
                  width: `${bboxRect.width}px`,
                  height: `${bboxRect.height}px`,
                }}
                className="absolute pointer-events-none rounded-xs border-2 border-[#EC691F] bg-[#EC691F]/22 shadow-[0_0_18px_rgba(236,105,31,0.55)]"
              />
            )}
          </div>
        )}
      </div>
    </div>
  );
};
