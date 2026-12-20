import React, { useEffect, useState } from "react";
import { API_BASE, getAccessToken } from "../api";

interface Props {
  cropPath: string;
  alt: string;
  zoom?: number;
  onLoadError?: (failed: boolean) => void;
}

export const AuthCropImage: React.FC<Props> = ({ cropPath, alt, zoom = 1, onLoadError }) => {
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    setSrc(null);
    setError(null);

    async function load() {
      try {
        const token = getAccessToken();
        const res = await fetch(`${API_BASE}/api/v1/crops/${encodeURIComponent(cropPath)}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const blob = await res.blob();
        if (!active) return;
        objUrl = URL.createObjectURL(blob);
        setSrc(objUrl);
        onLoadError?.(false);
      } catch (e: any) {
        if (active) {
          setError(e?.message || "Failed to load crop");
          onLoadError?.(true);
        }
      }
    }

    if (cropPath) load();
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [cropPath]);

  if (error) {
    return (
      <div className="p-3 text-xs font-mono text-rose-300 bg-rose-950/30 border border-rose-500/30 rounded-lg">
        Crop unavailable ({error})
      </div>
    );
  }
  if (!src) {
    return <div className="h-24 rounded-lg bg-white/[0.04] animate-pulse" />;
  }
  return (
    <img
      src={src}
      alt={alt}
      style={{ transform: `scale(${zoom})`, transformOrigin: "top left" }}
      className="bg-white rounded p-1.5 transition-transform"
    />
  );
};
