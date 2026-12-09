import { Component, type ReactNode } from "react";

/** Keeps one broken page from blanking the whole console; navigating away resets it. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey: string }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          <div className="font-medium">This page failed to display.</div>
          <div className="mt-1 text-xs">{this.state.error.message}</div>
        </div>
      );
    }
    return this.props.children;
  }
}
