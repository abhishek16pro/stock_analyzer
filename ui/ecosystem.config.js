module.exports = {
  apps: [
    {
      name: "Stock-Analyzer-UI",
      cwd: __dirname,
      // Run Next directly: `npm start` hard-codes `-p 3000` in package.json, which overrides PORT.
      script: "node_modules/next/dist/bin/next",
      args: "start -H 127.0.0.1 -p 9000",
      env: {
        NODE_ENV: "production"
      }
    }
  ]
};
