# Minecraft-Mod-Checker
Test your mod across Minecraft versions fast and easy.


Drop your mod .jar in the same folder with all the other mods, pick your RAM, and go through a simple yes-or-no checklist. It moves to the next version on its own, saves your spot for later, and puts every tested version into one clean Desktop folder with Java notes



# THIS IS HOW IT SHOULD LOOK LIKE
<img width="758" height="342" alt="image" src="https://github.com/user-attachments/assets/e475a739-494f-411f-886e-f68357623b43" />


# What It Does
Keeps everything in one place: Works from C:\Users\louis\Desktop\test_mods, which holds the Forge starter packs (MDK folders) and the mod .jar file you drop in.

Yes-or-no checklist: Shows a simple yes-or-no check for each version as you test it.

Moves on by itself: After you finish one version, it jumps straight to the next Minecraft version.

Save and pick up later: Saves your progress so you can stop and come back to the same spot.

Custom RAM setting: Lets you choose how much memory (RAM) to give Minecraft—such as 16 GB (-Xmx16G)—when you need more power.

Clean final folder: Makes one folder on the Desktop for each mod with all its tested versions inside, using the name (mod_name)-(loader)-version.

Java notes: Writes down which Java version was used for each tested version.


# What is needed

A 64-bit Windows PC with enough memory and space: Needs enough hard drive space for all Forge folders and game files, plus enough RAM for Minecraft (this setup uses Windows 11 Home and 64 GB of RAM, so a 16 GB limit fits easily).   Python: Needed to run mod_tester.py from a code editor or command window.The test_mods folder and Forge MDK files: Needs a Forge MDK starter folder for each Minecraft version you want to check, along with the mod .jar file placed inside test_mods.The right Java version for each game version: Older Minecraft versions need Java 8, Minecraft 1.17 to 1.20.4 uses Java 17, and newer ones need Java 21 or newer—using a Java version that is too new (like Java 27) makes older Forge builds fail.   Internet for the first setup: Needed once to download the MDK packs, needed Java versions, and the game files Forge pulls down the first time each version runs.A person to test each version: Someone still has to open the world, check that the mod works, and mark yes or no on the checklist.
