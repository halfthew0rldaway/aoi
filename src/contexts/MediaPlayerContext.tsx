import * as React from "react";
import type { MediaEmbedItem } from "@/lib/media-embed";

export interface MediaPlayerContextValue {
  queue: MediaEmbedItem[];
  activeId: string | null;
  minimized: boolean;
  pinMedia: (item: MediaEmbedItem) => void;
  selectMedia: (id: string) => void;
  removeMedia: (id: string) => void;
  clearQueue: () => void;
  toggleMinimized: () => void;
}

const MediaPlayerContext = React.createContext<MediaPlayerContextValue | null>(
  null,
);

export function MediaPlayerProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const [queue, setQueue] = React.useState<MediaEmbedItem[]>([]);
  const [activeId, setActiveId] = React.useState<string | null>(null);
  const [minimized, setMinimized] = React.useState(false);

  const pinMedia = React.useCallback((item: MediaEmbedItem) => {
    setQueue((prev) => {
      const exists = prev.some((m) => m.id === item.id);
      return exists ? prev : [...prev, item];
    });
    setActiveId(item.id);
    setMinimized(false);
  }, []);

  const selectMedia = React.useCallback((id: string) => {
    setActiveId(id);
    setMinimized(false);
  }, []);

  const removeMedia = React.useCallback((id: string) => {
    setQueue((prev) => {
      const next = prev.filter((m) => m.id !== id);
      setActiveId((curr) => (curr === id ? (next[0]?.id ?? null) : curr));
      return next;
    });
  }, []);

  const clearQueue = React.useCallback(() => {
    setQueue([]);
    setActiveId(null);
  }, []);

  const toggleMinimized = React.useCallback(() => {
    setMinimized((prev) => !prev);
  }, []);

  const value = React.useMemo<MediaPlayerContextValue>(
    () => ({
      queue,
      activeId,
      minimized,
      pinMedia,
      selectMedia,
      removeMedia,
      clearQueue,
      toggleMinimized,
    }),
    [
      queue,
      activeId,
      minimized,
      pinMedia,
      selectMedia,
      removeMedia,
      clearQueue,
      toggleMinimized,
    ],
  );

  return (
    <MediaPlayerContext.Provider value={value}>
      {children}
    </MediaPlayerContext.Provider>
  );
}

export function useMediaPlayer(): MediaPlayerContextValue | null {
  return React.useContext(MediaPlayerContext);
}
