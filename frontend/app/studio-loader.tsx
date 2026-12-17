"use client";

import dynamic from "next/dynamic";

// The studio reads window/location, canvas and video APIs, so it renders only in the browser.
const Studio = dynamic(() => import("@/components/Studio"), {
  ssr: false,
  loading: () => (
    <div className="grid min-h-screen place-items-center text-sm text-ink-300">Loading Traffic Orchestra…</div>
  ),
});

export default function StudioLoader() {
  return <Studio />;
}
