import type { CalendarEvent } from "./types.ts";
import { haWsCommand } from "./ha-ws.ts";

interface HAConfig {
  baseUrl: string;
  token: string;
  calendarEntities: string[];
}

const STORAGE_KEY = "ha-config";

// Lokale Zeit MIT Zeitzonen-Offset formatieren, z.B. "2026-07-23T16:00:00+02:00".
// WICHTIG: Ohne Offset speichert Home Assistant den Termin als "floating"
// (zeitzonenlose) Zeit — und solche Termine lassen sich später NICHT mehr per
// calendar.delete_event löschen (HA vergleicht intern zeitzonenlose mit
// zeitzonen-bewusster Zeit → 400 Bad Request).
function fmtDateTimeTZ(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:00`;
  const offMin = -d.getTimezoneOffset();                 // Minuten östlich von UTC
  const sign = offMin >= 0 ? "+" : "-";
  const off = `${sign}${pad(Math.floor(Math.abs(offMin) / 60))}:${pad(Math.abs(offMin) % 60)}`;
  return `${date}T${time}${off}`;
}

export function loadConfig(): HAConfig | null {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as HAConfig;
  } catch {
    return null;
  }
}

export function saveConfig(config: HAConfig): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
}

export class HAClient {
  constructor(private config: HAConfig) {}

  private async request<T>(path: string): Promise<T> {
    const response = await fetch(`${this.config.baseUrl}${path}`, {
      headers: {
        Authorization: `Bearer ${this.config.token}`,
        "Content-Type": "application/json",
      },
    });
    if (!response.ok) {
      throw new Error(`HA request failed: ${response.status} ${response.statusText}`);
    }
    return response.json() as Promise<T>;
  }

  async listCalendars(): Promise<{ entity_id: string; name: string }[]> {
    return this.request("/api/calendars");
  }

  async getEvents(entityId: string, start: Date, end: Date): Promise<CalendarEvent[]> {
    const startIso = start.toISOString();
    const endIso = end.toISOString();
    const raw = await this.request<RawHAEvent[]>(
      `/api/calendars/${entityId}?start=${encodeURIComponent(startIso)}&end=${encodeURIComponent(endIso)}`,
    );
    return raw.map((event) => normalizeEvent(event, entityId));
  }

  async getAllEvents(start: Date, end: Date): Promise<CalendarEvent[]> {
    const results = await Promise.allSettled(
      this.config.calendarEntities.map((entityId) => this.getEvents(entityId, start, end)),
    );
    const events: CalendarEvent[] = [];
    const errors: string[] = [];
    for (const r of results) {
      if (r.status === "fulfilled") events.push(...r.value);
      else errors.push(r.reason instanceof Error ? r.reason.message : String(r.reason));
    }
    if (errors.length > 0 && events.length === 0) throw new Error(errors[0]);
    // Dedup only by HA uid — fingerprint dedup is done in the caller AFTER
    // the pendingDeletes filter so that hidden events can correctly suppress
    // sibling duplicates that share the same (entity+start+summary) fingerprint.
    const seenUid = new Set<string>();
    const deduped = events.filter((e) => {
      if (seenUid.has(e.uid)) return false;
      seenUid.add(e.uid);
      return true;
    });
    return deduped.sort((a, b) => a.start.getTime() - b.start.getTime());
  }

  async createEvent(
    entityId: string,
    summary: string,
    start: Date,
    end: Date,
    allDay: boolean,
    opts?: { location?: string; description?: string; rrule?: string },
  ): Promise<void> {
    const pad = (n: number) => String(n).padStart(2, "0");
    const fmtDate = (d: Date) =>
      `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

    const body: Record<string, string> = { entity_id: entityId, summary };
    if (allDay) {
      body.start_date = fmtDate(start);
      body.end_date = fmtDate(end);
    } else {
      body.start_date_time = fmtDateTimeTZ(start);
      body.end_date_time = fmtDateTimeTZ(end);
    }
    if (opts?.location) body.location = opts.location;
    if (opts?.description) body.description = opts.description;
    if (opts?.rrule) body.rrule = opts.rrule;

    const res = await fetch(`${this.config.baseUrl}/api/services/calendar/create_event`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.config.token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      let detail = "";
      try {
        const raw = (await res.text()).trim();
        const parsed = JSON.parse(raw) as { message?: string };
        detail = typeof parsed.message === "string" ? parsed.message : raw;
      } catch { /* ignore */ }
      console.error(`[create_event] FAILED ${res.status}: ${detail || "(empty)"}\n  request: ${JSON.stringify(body)}`);
      throw new Error(`HA create_event failed: ${res.status}${detail ? `: ${detail}` : ""}`);
    }
  }

  async updateEvent(
    entityId: string,
    uid: string,
    summary: string,
    start: Date,
    end: Date,
    allDay: boolean,
    opts?: { location?: string; description?: string; rrule?: string },
  ): Promise<boolean> {
    const pad = (n: number) => String(n).padStart(2, "0");
    const fmtDate = (d: Date) =>
      `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

    // Wie beim Löschen: es gibt KEINEN REST-Service calendar.update_event —
    // Ändern läuft nur über die WebSocket-API (calendar/event/update). Das
    // "event"-Objekt trägt dtstart/dtend (Datum bzw. zeitzonen-bewusste Zeit).
    const event: Record<string, unknown> = { summary };
    if (allDay) {
      event.dtstart = fmtDate(start);
      event.dtend = fmtDate(end);
    } else {
      event.dtstart = fmtDateTimeTZ(start);
      event.dtend = fmtDateTimeTZ(end);
    }
    if (opts?.location) event.location = opts.location;
    if (opts?.description) event.description = opts.description;
    if (opts?.rrule) event.rrule = opts.rrule;

    try {
      await haWsCommand(this.config, { type: "calendar/event/update", entity_id: entityId, uid, event });
      return true;
    } catch (err) {
      console.error("[update_event] WS failed:", err instanceof Error ? err.message : err);
      return false; // Aufrufer fällt auf „neu anlegen + löschen" zurück
    }
  }

  async deleteEvent(entityId: string, uid: string, recurrenceId?: string): Promise<void> {
    // WICHTIG: Es gibt KEINEN REST-Service calendar.delete_event. Löschen läuft
    // in HA nur über die WebSocket-API (calendar/event/delete).
    const command: Record<string, unknown> = {
      type: "calendar/event/delete",
      entity_id: entityId,
      uid,
    };
    if (recurrenceId) {
      command.recurrence_id = recurrenceId;
      command.recurrence_range = "THISANDFUTURE";
    }
    try {
      await haWsCommand(this.config, command);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      // 404-Semantik: „nicht gefunden" heißt schon gelöscht — als httpStatus 404
      // markieren, damit die Aufrufer es als „bereits weg" behandeln.
      const alreadyGone = /not found|no event|nicht gefunden/i.test(detail);
      const e = new Error(`HA delete_event: ${detail} (entity=${entityId} uid=${uid})`);
      (e as Error & { httpStatus: number }).httpStatus = alreadyGone ? 404 : 0;
      throw e;
    }
  }

  // Diagnostic: return whatever HA knows about a calendar entity so the
  // user can confirm which integration is providing it.
  async getEntityState(entityId: string): Promise<unknown> {
    return this.request(`/api/states/${entityId}`);
  }
}

interface RawHAEvent {
  summary: string;
  uid?: string;
  recurrence_id?: string;
  description?: string;
  location?: string;
  start: { dateTime?: string; date?: string };
  end: { dateTime?: string; date?: string };
}

function parseDateStr(str: string): Date {
  // Date-only strings (e.g. "2026-05-23") must be parsed as local midnight,
  // not UTC midnight — otherwise timezone shifts cause wrong day comparisons.
  if (/^\d{4}-\d{2}-\d{2}$/.test(str)) {
    const [y, m, d] = str.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  return new Date(str);
}

function normalizeEvent(raw: RawHAEvent, calendarId: string): CalendarEvent {
  const allDay = Boolean(raw.start.date && !raw.start.dateTime);
  const startStr = raw.start.dateTime ?? raw.start.date!;
  const endStr = raw.end.dateTime ?? raw.end.date!;
  const startDate = parseDateStr(startStr);
  const startMs = startDate.getTime();
  let endDate = parseDateStr(endStr);
  // All-day events follow the iCal exclusive DTEND convention (end = last inclusive day + 1).
  // Subtract 1 day so our filters (>=) and bar layout work with the inclusive last day.
  if (allDay && endDate > startDate) {
    endDate = new Date(endDate.getTime() - 86_400_000);
  }
  return {
    // Use epoch ms (not the raw string) so the fallback UID is stable
    // regardless of whether HA returns "+02:00" or "Z" timezone format.
    uid: raw.uid ?? `${calendarId}-${startMs}-${raw.summary}`,
    // HA kann Termine ohne Titel liefern (summary null/fehlend). Ein fehlender
    // Titel ließ das Zeichnen der Woche abstürzen → Umblättern blieb hängen.
    summary: typeof raw.summary === "string" && raw.summary.trim() ? raw.summary : "(ohne Titel)",
    start: startDate,
    end: endDate,
    allDay,
    description: raw.description,
    location: raw.location,
    memberId: calendarId,
    recurrenceId: raw.recurrence_id,
  };
}
