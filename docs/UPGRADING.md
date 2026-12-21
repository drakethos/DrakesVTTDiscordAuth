# After a Foundry upgrade

Re-check `docs/FOUNDRY-INTERNALS.md` against the new build:
1. `POST /join` `join` and `loginAs` still behave the same.
2. `modifyDocument` still creates users.
3. A world's `users` DB still has the same record shape and password hash scheme
   (compare a record the seeder wrote against one Foundry wrote).
4. Run the live smoke test in `docs/SETUP.md` step 7.
Record the result in `docs/JOURNAL.md`.
