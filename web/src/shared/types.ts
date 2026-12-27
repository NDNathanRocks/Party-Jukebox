export interface TrackLite {
  ref?: string;
  video_id: string | null;
  title: string;
  artist: string;
  duration: number;
  thumbnail: string | null;
  album?: string | null;
  status?: "queued" | "playing" | "played" | null;
  too_long?: boolean;
}

export interface QueueItem extends TrackLite {
  id: string;
  added_by: string | null;
  score: number;
  up: number;
  down: number;
  pinned?: boolean;
  locked?: boolean;
  filler?: boolean;
  my_vote?: number;
  mine?: boolean;
  guest_id?: string;
}

export interface NowPlaying extends TrackLite {
  source: "guest" | "filler" | "external";
  added_by: string | null;
  position: number;
  position_at: number;
  is_playing: boolean;
  skip_votes: number;
  skip_needed: number;
  i_voted_skip: boolean;
  /** this guest added it (guests only) */
  mine?: boolean;
}

export interface RecentSong {
  video_id: string;
  title: string;
  artist: string;
  thumbnail: string | null;
  played_at: number;
  added_by: string | null;
  source: "guest" | "filler" | "external";
}

/** What a TV screen says it's showing: sent by the TV, shown to the host. */
export interface TvStatus {
  video_id: string | null;
  video: "video" | "starting" | "no_video" | "unsynced" | "blocked" | "gave_up" | "off" | "loading" | "idle";
  lyrics: "synced" | "plain" | "instrumental" | "none" | "loading" | "off" | "idle";
  at?: number;
}

export interface LyricLine {
  t: number;
  text: string;
  words?: { t: number; w: string }[];
}

export interface Media {
  video_id: string;
  ready: boolean;
  lyrics: { synced: LyricLine[] | null; plain: string | null; instrumental: boolean } | null;
  video: {
    video_id: string;
    duration: number;
    synced: boolean;
    offset: number;
    /** [audio start, video start, length] in seconds: YouTube Music's own song-to-video time map */
    segments?: [number, number, number][];
  } | null;
}

export interface PlayerStatus {
  /** the TV and the host only */
  agent?: boolean;
  /** the TV and the host only */
  player?: boolean;
  player_kind?: string;
  host_paused?: boolean;
  /** by the host or at the PC; phones only */
  paused?: boolean;
  last_error?: string;
  online?: boolean;
  /** as it is on the party PC, or null */
  volume?: number | null;
}

export interface PartyState {
  version: number;
  server_time: number;
  now_playing: NowPlaying | null;
  queue: QueueItem[];
  rules: {
    max_waiting_per_guest: number;
    max_song_minutes: number;
    theme: string;
    allow_downvotes: boolean;
    adds_paused: boolean;
    /** the TV shows the code to join */
    show_join?: boolean;
    tv_mode: "video_lyrics" | "lyrics" | "video" | "info";
    lyrics_size: "s" | "m" | "l" | "xl";
    lyrics_offset: number;
    video_offset: number;
    speaker_delay: number;
  };
  active_guests: number;
  fallback: { show: boolean; url: string };
  announcement: string;
  /** the server has just restarted and is waiting for the party's backup */
  restoring?: boolean;
  /** TV and host: where guests join, when the server knows */
  join_url?: string;
  filler_name: string;
  recent?: RecentSong[];
  player: PlayerStatus;
  me?: { name: string; muted: boolean; banned: boolean; waiting: number } | null;
  media?: Media | null;
  // host only
  pin_is_published?: boolean;
  rules_full?: Record<string, number | boolean | string>;
  guests?: { id: string; name: string; muted: boolean; banned: boolean; active: boolean; waiting: number; joined_at: number }[];
  filler?: { name: string; url: string; count: number };
  fallback_url?: string;
  clients?: { guest: number; tv: number };
  tv_status?: TvStatus[];
}

export interface PartyEvent {
  type: "event";
  kind: "added" | "now_playing" | "skipped" | "unavailable";
  title: string;
  artist?: string;
  by?: string | null;
  thumbnail?: string | null;
}

export interface PosMsg {
  type: "pos";
  video_id: string;
  position: number;
  position_at: number;
  is_playing: boolean;
  server_time: number;
}
