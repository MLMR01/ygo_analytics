# Chain and effect integration after Milestone 1.6

**Recommendation | CONDITIONAL GO.** The tested chain, targeting, cost, and replay paths are ready for use within the supported message set. Card declarations and player-hint-bearing lines still stop the structured runner. Treat those runs as incomplete when collecting duel or combo statistics.

The suite uses pinned OCGCore 11.0 at e7f3e9b on Debian 13 x86-64 with CPython 3.12.14. Short, ordered decks isolate each scenario and let completed duels reach a native end condition. Each controller uses its own seat observation, and its encoded replies are compared with the submitted bytes. Completed runs use the existing replay API to compare native frames, decisions, responses, and results in a fresh duel. Unsupported cases run twice to check the deterministic prefix and confirm that replay rejects an incomplete recording. State assertions use native query-backed observations and check the relevant movement, chain, or position events. Production code was untouched.

The 35-test baseline passed. The full suite with the new integration module passed all 50 tests, including assertions for the known unsupported boundaries. Package installation and pip check succeeded.

## Scenario results

| ID | Result | Executed evidence |
|---|---|---|
| CHN-01 | PASS | Mystical Space Typhoon was link 1 for seat 1. Jar of Greed was link 2 for seat 0. The opposing set target's identity stayed hidden. |
| CHN-02 | PASS | Jar of Greed drew one card before the engine began resolving link 1. Solving and solved indices were 2, 1. |
| CHN-03 | PASS | Solemn Judgment produced CHAIN_NEGATED for link 1. Pot of Greed moved to the Graveyard, drew no cards, and the Judgment player had 4,000 LP. |
| CHN-04 | PASS | Skill Drain chained to Stratos. The engine emitted CHAIN_DISABLED for link 1 and no search movement occurred. |
| CHN-05 | PASS | Solemn Judgment responded to Battle Ox's summon attempt. The engine emitted the attempt and Graveyard movement without a successful-summon event. |
| CHN-06 | PASS | Book of Moon's selector was seat 1. Its candidate address matched the face-up opponent monster, and the position-change event used that slot. |
| CHN-07 | PASS | Raigeki moved Battle Ox to the Graveyard without a targeting prompt or target event. |
| CHN-08 | PASS | Twin Twisters asked seat 1 to select a card from its own hand for the discard. The two opposing targets had the same passcode and distinct slots, and both were removed. |
| CHN-09 | PASS | Solemn Warning emitted a 2,000 LP payment for seat 0. A later native query showed 6,000 LP. |
| CHN-10 | PASS | A second Spellbook of Secrets stayed in hand and was absent from the activation menu after the first resolved. It was offered on that player's next turn. |
| CHN-11 | PASS | Dark Hole moved Sangan and Shadow Mist from the field to the Graveyard. They formed links 1 and 2 of a new chain and resolved in reverse order. |
| CHN-12 | PASS | Choosing Shadow Mist added its link. Passing omitted that link while Sangan still resolved. Both paths completed and replayed. |
| CHN-13 | PASS | Book of Moon and Compulsory Evacuation Device referenced the same monster slot. Compulsory returned Battle Ox to hand first. Book did not change that monster's position. |
| CHN-14 | PARTIAL | Mind Crush chained to Pot of Greed. Native message 142 identified seat 0 as declarer and stopped the run before the structured decision or resolution. The unsupported prefix reproduced exactly. |
| CHN-15 | PASS | Native queries still showed face-up Skill Drain and Stratos after the chain, with seat 0 at 7,000 LP. The chain trace verified effect suppression. |
| CHN-16 | PASS with substitute | Threatening Roar removed attack candidates from seat 1's turn-2 menu. The same Battle Ox was offered on turn 4. Dimensional Barrier was PARTIAL and stopped on two MSG_PLAYER_HINT frames after seat 0 submitted Fusion. |
| CHN-17 | PASS with substitute | Horus the Black Flame Dragon LV6 and Battle Ox were visible before Raigeki. The native-backed next-turn view showed Horus on the field and Battle Ox in the Graveyard. |

**Totals | 16 PASS, 1 PARTIAL, 0 FAIL, 0 NOT EXECUTED.** Dimensional Barrier is a supplemental partial fixture for CHN-16. Horus substitutes for The Arrival so the immunity test can start from ordered decks and use the full production replay path.

## Coverage defects and limits

- **MSG_ANNOUNCE_CARD (142)** carries a seat and declaration-filter opcodes. Mind Crush cannot complete through the controller because the SDK has no declaration prompt encoder. The test sent no declaration response.
- **MSG_PLAYER_HINT (165)** carries a recipient, hint type, and description. The Dimensional Barrier run accepted the encoded Fusion choice, then halted on the add-hint frames for both players. Application and expiry of that particular restriction remain unverified through the structured runner.
- The SDK keeps opposing candidate passcodes out of selection prompts, even for an already public monster. The Book of Moon test joins the prompt's address to the seat's public board view. These tests cover the selected paths on the pinned runtime.

## Reproduce

Run these commands from the repository root in the provisioned Python environment.

~~~sh
python -m pip install --no-build-isolation --no-deps .
python -m pip check
YGO_TEST_RUNTIME=.ygo-runtime python -u -X faulthandler -m unittest discover -s tests -p test_chain_integration.py -v
YGO_TEST_RUNTIME=.ygo-runtime python -u -X faulthandler -m unittest discover -s tests -v
~~~

## Representative Python output

~~~text
CHN-01/02 completed steps=116 decisions=42 unsupported=[] detail=None links= [(1, 5318639), (2, 83968380)] resolved= [2, 1]
CHN-11/12 completed steps=151 decisions=54 unsupported=[] detail=None links= [(1, 53129443), (1, 26202165), (2, 50720316)] resolved= [1, 2, 1]
CHN-14 unsupported steps=39 decisions=13 unsupported=[142] detail=Unsupported OCGCore message 142 links= [(1, 55144522), (2, 15800838)] resolved= []
CHN-16 unsupported steps=45 decisions=16 unsupported=[165, 165] detail=Unsupported OCGCore message 165 links= [(1, 24094653), (2, 83326048)] resolved= []
CHN-16 attack candidates: turn 2=0, turn 4=1
CHN-17 after Raigeki: Horus remains, Battle Ox in GY
~~~
