import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

interface ErrorBoundaryProps {
  children: ReactNode;
  title?: string;
  description?: string;
  variant?: "page" | "stage";
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string | null;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = {
    hasError: false,
    errorMessage: null,
  };

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    const errorMessage =
      error instanceof Error
        ? error.message
        : typeof error === "string"
          ? error
          : "Unbekannter Laufzeitfehler";
    return { hasError: true, errorMessage };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("[ErrorBoundary] Uncaught UI/WebGL error:", error, info.componentStack);
  }

  private handleRetry = (): void => {
    this.setState({ hasError: false, errorMessage: null });
  };

  private handleReload = (): void => {
    if (typeof window !== "undefined") {
      window.location.reload();
    }
  };

  override render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const {
      title = "Darstellung unterbrochen",
      description = "Bei der Darstellung der Ansicht ist ein unerwarteter Fehler aufgetreten (z. B. WebGL-Kontextverlust oder Laufzeitfehler).",
      variant = "page",
    } = this.props;

    return (
      <div
        className={`error-boundary-shell ${variant === "stage" ? "error-boundary-stage" : "error-boundary-page"}`}
        role="alert"
      >
        <div className="error-boundary-card">
          <div className="error-boundary-kicker">
            <AlertTriangle size={14} aria-hidden="true" />
            <span>Wiederherstellbarer Ansichtsfehler</span>
          </div>
          <h2 className="error-boundary-title">{title}</h2>
          <p className="error-boundary-desc">{description}</p>
          {this.state.errorMessage && (
            <pre className="error-boundary-detail">{this.state.errorMessage}</pre>
          )}
          <div className="error-boundary-actions">
            <button
              type="button"
              className="btn-editorial active"
              onClick={this.handleReload}
            >
              <RotateCcw size={13} />
              Seite neu laden
            </button>
            <button type="button" className="btn-editorial" onClick={this.handleRetry}>
              Ansicht erneut versuchen
            </button>
          </div>
        </div>
      </div>
    );
  }
}
