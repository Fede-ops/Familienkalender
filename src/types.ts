export interface FamilyMember {
  id: string;
  name: string;
  initial: string;
  color: string;
}

export interface CalendarEvent {
  uid: string;
  summary: string;
  start: Date;
  end: Date;
  allDay: boolean;
  description?: string;
  location?: string;
  memberId?: string;
  recurrenceId?: string;
  /** Nur Anzeige-Kopien: Hinweis „Ortszeit …“, wenn in der Zeitzone des Ortes angezeigt. */
  tzNote?: string;
}

export type ViewMode = "week" | "month";

export type TabKey = "kalender" | "todo" | "einkauf";

export interface ShoppingItem {
  id: string;
  name: string;
  category: string;
  checked: boolean;
  /** Kategorie wurde per KI (Poller) gesetzt — nicht durch Stichwörter überschreiben. */
  aiCat?: boolean;
}

export interface TodoItem {
  id: string;
  title: string;
  category: string;
  completed: boolean;
  createdAt: number;
  memberId?: string;
  /** Erinnerungszeitpunkt (Epoch ms) — Push-Benachrichtigung via Poller. */
  remindAt?: number;
  /** Kategorie wurde per KI (Poller) gesetzt — nicht durch Stichwörter überschreiben. */
  aiCat?: boolean;
}
