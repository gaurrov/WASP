import { Link } from "react-router";
import Layout from "../components/Layout";
import { EmptyState, buttonClass } from "../components/ui";

/** Any address WASP doesn't have a page for. */
export default function NotFound() {
  return (
    <Layout>
      <EmptyState
        title="There's no page at this address"
        body="The link may be old or mistyped. Your overview and queue are one click away."
        action={
          <Link to="/" className={buttonClass("primary")}>
            Go to the overview
          </Link>
        }
      />
    </Layout>
  );
}
