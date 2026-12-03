import { apiFetch } from './client';
import type { TradeoffResponse } from './types';

/** Work-slack trade-off from the committed benchmark (synthetic scenarios; nothing is solved). */
export const fetchTradeoff = () => apiFetch<TradeoffResponse>('/benchmark/tradeoff');
