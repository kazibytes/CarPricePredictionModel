import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import meta from "../../../contract/meta.json";
import type { Meta } from "../types";
import { buildRequest, CarForm, EMPTY_FORM, validate } from "./CarForm";
import type { FormState } from "./CarForm";

const META = meta as unknown as Meta;

const VALID: FormState = {
  ...EMPTY_FORM,
  make: " Toyota ",
  model_name: "Corolla",
  model_year: "2018",
  mileage: "65,000",
  transmission: "Automatic",
  assembly: "Local",
  city: "Lahore",
  registered_in: "Lahore",
};

describe("validate", () => {
  it("accepts a complete form", () => {
    expect(validate(VALID, META)).toEqual({});
  });

  it("flags every missing required field", () => {
    expect(Object.keys(validate(EMPTY_FORM, META)).sort()).toEqual(
      ["assembly", "city", "make", "mileage", "model_name", "model_year", "registered_in", "transmission"].sort(),
    );
  });

  it.each([
    [{ model_year: "1949" }, "model_year"],
    [{ model_year: "2027" }, "model_year"],
    [{ model_year: "20x8" }, "model_year"],
    [{ mileage: "-1" }, "mileage"],
    [{ mileage: "1000000" }, "mileage"],
    [{ engine_capacity: "100" }, "engine_capacity"],
    [{ engine_capacity: "9000" }, "engine_capacity"],
  ])("rejects %j", (patch, field) => {
    expect(validate({ ...VALID, ...patch }, META)).toHaveProperty(field);
  });

  it("does not require a registration city for unregistered cars", () => {
    expect(validate({ ...VALID, registered_in: "", unregistered: true }, META)).toEqual({});
  });
});

describe("buildRequest", () => {
  it("trims, parses numbers and sends only what was filled in", () => {
    expect(buildRequest(VALID, "web-abc")).toEqual({
      make: "Toyota",
      model_name: "Corolla",
      model_year: 2018,
      mileage: 65_000,
      fuel_type: "Petrol",
      transmission: "Automatic",
      assembly: "Local",
      city: "Lahore",
      registered_in: "Lahore",
      client_id: "web-abc",
    });
  });

  it("adds optional fields when present and omits registration for unregistered cars", () => {
    const request = buildRequest(
      { ...VALID, variant: " Altis ", engine_capacity: "1,800", color: "White", unregistered: true },
      "web-abc",
    );
    expect(request).toMatchObject({ variant: "Altis", engine_capacity: 1800, color: "White" });
    expect(request).not.toHaveProperty("registered_in");
  });
});

describe("<CarForm>", () => {
  const user = userEvent.setup();

  async function fillValid() {
    await user.type(screen.getByLabelText("Make"), "Toyota");
    await user.type(screen.getByLabelText("Model"), "Corolla");
    await user.type(screen.getByLabelText("Model year"), "2018");
    await user.type(screen.getByLabelText("Mileage (km)"), "65000");
    await user.click(screen.getByRole("radio", { name: "Automatic" }));
    await user.click(screen.getByRole("radio", { name: "Local" }));
    await user.type(screen.getByLabelText("City"), "Lahore");
    await user.type(screen.getByLabelText("Registered in"), "Lahore");
  }

  it("offers only the models of the chosen make", async () => {
    const { container } = render(<CarForm meta={META} busy={false} onSubmit={vi.fn()} />);
    const options = () =>
      Array.from(container.querySelectorAll('datalist[id$="-models"] option')).map((o) =>
        o.getAttribute("value"),
      );
    expect(options()).toEqual([]);
    await user.type(screen.getByLabelText("Make"), "toyota");
    expect(options()).toEqual(["Corolla", "Vitz", "Yaris"]);
    await user.clear(screen.getByLabelText("Make"));
    await user.type(screen.getByLabelText("Make"), "Honda");
    expect(options()).toEqual(["City", "Civic"]);
  });

  it("blocks an incomplete submit, explains why and moves focus to the first problem", async () => {
    const onSubmit = vi.fn();
    render(<CarForm meta={META} busy={false} onSubmit={onSubmit} />);
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getAllByRole("alert").length).toBeGreaterThanOrEqual(6);
    expect(screen.getByLabelText("Make")).toHaveFocus();
    expect(screen.getByLabelText("Make")).toHaveAttribute("aria-invalid", "true");
  });

  it("clears a field's error as soon as the user edits it", async () => {
    render(<CarForm meta={META} busy={false} onSubmit={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(screen.getByText(/Enter the make/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Make"), "T");
    expect(screen.queryByText(/Enter the make/)).not.toBeInTheDocument();
  });

  it("submits the form state when everything is valid", async () => {
    const onSubmit = vi.fn();
    render(<CarForm meta={META} busy={false} onSubmit={onSubmit} />);
    await fillValid();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0]?.[0]).toMatchObject({
      make: "Toyota",
      model_year: "2018",
      transmission: "Automatic",
      assembly: "Local",
    });
  });

  it("'Not registered' disables the registration field and drops its requirement", async () => {
    const onSubmit = vi.fn();
    render(<CarForm meta={META} busy={false} onSubmit={onSubmit} />);
    await fillValid();
    await user.clear(screen.getByLabelText("Registered in"));
    await user.click(screen.getByLabelText("Not registered"));
    expect(screen.getByLabelText("Registered in")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).toHaveBeenCalled();
  });

  it("shows messages that came back from the server", () => {
    render(
      <CarForm meta={META} busy={false} serverErrors={{ mileage: "Input should be at least 0" }} onSubmit={vi.fn()} />,
    );
    expect(screen.getByText("Input should be at least 0")).toBeInTheDocument();
  });

  it("disables everything while an estimate is running", () => {
    render(<CarForm meta={META} busy onSubmit={vi.fn()} />);
    const form = screen.getByRole("form", { name: "Car details" });
    expect(within(form).getByRole("button", { name: "Estimating…" })).toBeDisabled();
    expect(screen.getByLabelText("Make")).toBeDisabled();
  });
});
