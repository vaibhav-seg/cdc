/**
 * Redux Provider component
 */
'use client';

import { Provider } from 'react-redux';
import { store } from '@/lib/store/store';
import { useEffect } from 'react';
import { wsClient } from '@/lib/websocket/client';

export function ReduxProvider({ children }: { children: React.ReactNode }) {
  useEffect(() => {
    // Only connect WebSocket if not disabled via environment variable
    // Check both process.env and window.__NEXT_DATA__ for Next.js env vars
    const disableWS = typeof window !== 'undefined'
      ? (window as any).__NEXT_DATA__?.env?.NEXT_PUBLIC_DISABLE_WS === 'true' 
        || process.env.NEXT_PUBLIC_DISABLE_WS === 'true'
      : process.env.NEXT_PUBLIC_DISABLE_WS === 'true';
    
    if (!disableWS) {
      wsClient.connect();
    }

    // Cleanup on unmount
    return () => {
      wsClient.disconnect();
    };
  }, []);

  return <Provider store={store}>{children}</Provider>;
}

