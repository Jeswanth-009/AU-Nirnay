import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { ZoomIn, ZoomOut, FileText, Crosshair } from "lucide-react";
import { API_BASE, type LineageField } from "../api";

// Served directly from frontend/public/pdf.worker.min.mjs (exact version match)
pdfjsLib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

type PdfCacheMap = Map<string, pdfjsLib.PDFDocumentProxy>;

interface Props {
  field: LineageField | null;
}

export const PdfSourceViewer: React.FC<Props> = ({ field }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const pdfCache = useRef<PdfCacheMap>(new Map());
  const renderTaskRef = useRef<pdfjsLib.RenderTask | null>(null);

  const [scale, setScale] = useState(1.15);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pageInfo, setPageInfo] = useState<string>("");

  useEffect(() => {
    let cancelled = false;

    async function render() {
      if (!field || !canvasRef.current) return;
      setLoading(true);
      setErr(null);

      try {
        // Cancel any in-flight render before drawing a new page
        if (renderTaskRef.current) {
          try {
            renderTaskRef.current.cancel();
          } catch {
            // ignore cancellation exception
          }
          renderTaskRef.current = null;
        }

        const url = `${API_BASE}/api/v1/documents/${field.source_doc_id}/stream`;
        let pdf = pdfCache.current.get(url);
        if (!pdf) {
          const loadingTask = pdfjsLib.getDocument({ url });
          pdf = await loadingTask.promise;
          pdfCache.current.set(url, pdf);
        }

        const safePage = Math.min(Math.max(1, field.pdf_page), pdf.numPages);
        const page = await pdf.getPage(safePage);
        if (cancelled || !canvasRef.current) return;

        setPageInfo(`Page ${safePage} / ${pdf.numPages}`);

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        // Sharp HiDPI backing store with CSS display dimensions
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

        // Draw glowing amber bounding box & VERIFIED confidence pill over extracted cell
        if (field.bbox) {
          const baseW = field.bbox.pageWidth || viewport.width / scale;
          const baseH = field.bbox.pageHeight || viewport.height / scale;
          const sx = viewport.width / baseW;
          const sy = viewport.height / baseH;

          const rx = field.bbox.x0 * sx;
          const ry = field.bbox.y0 * sy;
          const rw = Math.max(18, (field.bbox.x1 - field.bbox.x0) * sx);
          const rh = Math.max(12, (field.bbox.y1 - field.bbox.y0) * sy);

          ctx.save();
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

          // Soft amber glow + border
          ctx.shadowColor = "rgba(245, 158, 11, 0.55)";
          ctx.shadowBlur = 10;
          ctx.fillStyle = "rgba(245, 158, 11, 0.24)";
          ctx.strokeStyle = "#F59E0B";
          ctx.lineWidth = 2.5;
          ctx.fillRect(rx - 4, ry - 3, rw + 8, rh + 6);
          ctx.strokeRect(rx - 4, ry - 3, rw + 8, rh + 6);

          // Floating VERIFIED pill above the box
          ctx.shadowBlur = 0;
          const pillText = `VERIFIED ${field.confidence.toFixed(2)} | ${field.raw_value}`;
          ctx.font = "bold 10px monospace";
          const tw = ctx.measureText(pillText).width + 12;
          const pillY = Math.max(6, ry - 21);

          ctx.fillStyle = "#065F46";
          ctx.fillRect(rx - 4, pillY, tw, 16);
          ctx.strokeStyle = "#34D399";
          ctx.lineWidth = 1;
          ctx.strokeRect(rx - 4, pillY, tw, 16);
          ctx.fillStyle = "#6EE7B7";
          ctx.fillText(pillText, rx + 2, pillY + 11.5);
          ctx.restore();

          // Smoothly center the highlighted cell vertically in the scroll pane
          const container = containerRef.current;
          if (container) {
            const targetTop = Math.max(0, ry - container.clientHeight * 0.35);
            container.scrollTo({ top: targetTop, behavior: "smooth" });
          }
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
  }, [field, scale]);

  return (
    <div className="flex flex-col h-full bg-[#070A10]">
      <div className="flex items-center justify-between px-4 py-2.5 bg-[#111827] border-b border-slate-800">
        <div className="flex items-center gap-2 text-xs font-mono truncate">
          <FileText className="w-4 h-4 text-amber-400 shrink-0" />
          {field ? (
            <>
              <span className="text-slate-100 font-semibold truncate">{field.file_name}</span>
              <span className="text-slate-500">|</span>
              <span className="text-amber-300 shrink-0">
                Printed p.{field.printed_page ?? "N/A"} (PDF p.{field.pdf_page})
              </span>
              {pageInfo && <span className="text-slate-500 shrink-0">[{pageInfo}]</span>}
            </>
          ) : (
            <span className="text-slate-400">
              Select a metric row to inspect its source PDF cell
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {field?.bbox && (
            <span className="hidden xl:inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/30 text-[10px] font-mono text-amber-300 mr-1">
              <Crosshair className="w-3 h-3" />
              BBox ({Math.round(field.bbox.x0)},{Math.round(field.bbox.y0)})
            </span>
          )}
          <button
            onClick={() => setScale((s) => Math.max(0.75, +(s - 0.15).toFixed(2)))}
            className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
            title="Zoom out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <span className="text-xs font-mono w-12 text-center text-slate-300">
            {Math.round(scale * 100)}%
          </span>
          <button
            onClick={() => setScale((s) => Math.min(2.2, +(s + 0.15).toFixed(2)))}
            className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
            title="Zoom in"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      <div
        ref={containerRef}
        className="flex-1 overflow-auto p-5 flex justify-center items-start relative"
      >
        {loading && (
          <div className="absolute top-3 right-4 z-10 px-3 py-1 rounded bg-slate-900/95 border border-amber-500/40 text-amber-300 text-xs font-mono">
            Jumping to PDF page &amp; highlighting cell...
          </div>
        )}
        {err ? (
          <div className="p-4 rounded bg-rose-950/40 border border-rose-500/40 text-rose-300 text-xs font-mono max-w-lg space-y-1">
            <div className="font-bold">PDF render error:</div>
            <div>{err}</div>
            <div className="text-slate-400 pt-1">
              Check: (1) FastAPI running on {API_BASE}, (2) frontend/public/pdf.worker.min.mjs exists.
            </div>
          </div>
        ) : (
          <canvas
            ref={canvasRef}
            className="rounded shadow-2xl border border-slate-700 bg-white"
          />
        )}
      </div>
    </div>
  );
};
