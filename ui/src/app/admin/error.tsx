'use client';

// Admin pages that can't load their data show the usual "couldn't load" page,
// inside the admin layout so the sidebar stays. Before, they showed an empty
// table, which read as "there is nothing" when the API was down.
export { default } from "../error";
