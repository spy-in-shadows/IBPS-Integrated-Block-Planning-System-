import { apiFetch } from './client';
import type { BlockItemResponse, BlockDetailResponse, TrainPathResponse } from './types';

export const fetchBlocks = (corridor?: string) => {
  const qs = corridor ? `?corridor=${encodeURIComponent(corridor)}` : '';
  return apiFetch<BlockItemResponse[]>(`/blocks${qs}`);
};

export const fetchTrainPaths = (corridor?: string) => {
  const qs = corridor ? `?corridor=${encodeURIComponent(corridor)}` : '';
  return apiFetch<TrainPathResponse[]>(`/trains${qs}`);
};

export const fetchBlockDetail = (blockId: string) =>
  apiFetch<BlockDetailResponse>(`/blocks/${encodeURIComponent(blockId)}`);
