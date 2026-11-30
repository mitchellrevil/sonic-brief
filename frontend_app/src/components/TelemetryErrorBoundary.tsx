import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";
import { captureException } from "@/lib/telemetry";

export class TelemetryErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: Error, _info: ErrorInfo) {
    captureException(error);
  }
  render() {
    if (this.state.failed)
      return (
        <div role="alert" className="p-6">
          Sonic encountered a problem.{" "}
          <button onClick={() => window.location.reload()}>Refresh</button>
        </div>
      );
    return this.props.children;
  }
}
