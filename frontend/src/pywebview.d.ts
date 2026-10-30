export {}

declare global {
  interface Window {
    pywebview?: {
      api?: {
        pick_save_path?: () => Promise<string | null>
        pick_open_path?: () => Promise<string | null>
      }
    }
  }
}
