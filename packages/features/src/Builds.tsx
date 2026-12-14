import { BuildControl } from "./RunControl";
import { BuildIndex } from "./BuildIndex";
import { DeliveryHistory } from "./DeliveryHistory";
import { Dialog } from "@overbuilt/ui";
export function Builds() {
  return (
    <>
      <header className="bar">
        <div className="here" id="here"></div>
        <div className="facts" id="facts"></div>
        <BuildControl />
        <a className="tool" id="standalone-logs" href="/logs">
          Run logs
        </a>
        <div className="tools">
          <button type="button" className="tool" id="foryou" hidden></button>
        </div>
      </header>

      {location.pathname === "/" ? (
        <main id="room" className="home">
          <div className="wall">
            <BuildIndex />
            <section className="nowband" aria-label="Working now" />
            <DeliveryHistory />
            <div className="roads" />
            <div className="projects" />
          </div>
        </main>
      ) : (
        <main id="room">
          <p className="empty" id="loading">
            Reading the run folders.
          </p>
        </main>
      )}
      <p className="lost" id="lost" role="status" hidden>
        The watch server is not answering. Trying again.
      </p>

      <Dialog className="sheet" id="m-text" aria-labelledby="m-text-t">
        <div className="box">
          <header>
            <div>
              <p className="eyebrow" id="m-text-e"></p>
              <h2 id="m-text-t"></h2>
            </div>
            <button
              type="button"
              className="tool"
              data-close=""
              aria-label="Close"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
          </header>
          <div className="body" id="m-text-b"></div>
        </div>
      </Dialog>
    </>
  );
}
